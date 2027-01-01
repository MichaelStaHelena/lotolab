"""SQLite com transações de escrita serializadas e trilha de auditoria."""

import json
import sqlite3
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from pathlib import Path

from .domain import canonical, iso_date, month_key, numbers, today

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_version(version INTEGER PRIMARY KEY);
INSERT OR IGNORE INTO schema_version VALUES(1);
CREATE TABLE IF NOT EXISTS budgets(
 month TEXT PRIMARY KEY, cents INTEGER NOT NULL CHECK(cents>=0));
CREATE TABLE IF NOT EXISTS contests(
 number INTEGER PRIMARY KEY CHECK(number>0), draw_date TEXT NOT NULL,
 numbers TEXT NOT NULL, source TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
 p11 INTEGER, p12 INTEGER, p13 INTEGER, p14 INTEGER, p15 INTEGER);
CREATE TABLE IF NOT EXISTS bets(
 id INTEGER PRIMARY KEY, contest INTEGER NOT NULL CHECK(contest>0), numbers TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','confirmed','cancelled')),
 created_at TEXT NOT NULL, paid_on TEXT, cost INTEGER,
 hits INTEGER, prize INTEGER, received INTEGER, received_on TEXT,
 receipt TEXT, receipt_type TEXT, receipt_name TEXT, note TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS bets_month ON bets(paid_on,status);
CREATE TABLE IF NOT EXISTS result_imports(
 id TEXT PRIMARY KEY, created_at TEXT NOT NULL, source TEXT NOT NULL,
 format TEXT NOT NULL, digest TEXT NOT NULL, raw BLOB NOT NULL,
 committed_at TEXT, report TEXT);
INSERT OR IGNORE INTO schema_version VALUES(2);
CREATE TABLE IF NOT EXISTS audit(
 id INTEGER PRIMARY KEY, at TEXT NOT NULL, action TEXT NOT NULL, payload TEXT NOT NULL);
"""


def now():
    return datetime.now(UTC).isoformat()


class Store:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = self.directory / "lotolab.sqlite3"
        with self.read() as db:
            db.executescript(SCHEMA)
            db.execute("PRAGMA journal_mode=WAL")
        self.path.chmod(0o600)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=15000")
        return db

    @contextmanager
    def read(self):
        db = self.connect()
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def write(self):
        with self.read() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    @staticmethod
    def audit(db, action, payload):
        db.execute(
            "INSERT INTO audit(at,action,payload) VALUES(?,?,?)",
            (now(), action, json.dumps(payload, ensure_ascii=False)),
        )

    def get(self, ident, db=None):
        if not 1 <= ident <= 2**63 - 1:
            raise ValueError("Aposta não encontrada.")
        if db is None:
            with self.read() as connection:
                return self.get(ident, connection)
        row = db.execute("SELECT * FROM bets WHERE id=?", (ident,)).fetchone()
        if row is None:
            raise ValueError("Aposta não encontrada.")
        return dict(row)

    def list_bets(self, month=None):
        with self.read() as db:
            if month:
                rows = db.execute(
                    "SELECT * FROM bets WHERE paid_on LIKE ? ORDER BY id DESC", (month + "%",)
                )
            else:
                rows = db.execute("SELECT * FROM bets ORDER BY id DESC")
            return [dict(r) for r in rows]

    def summary(self, month):
        month_key(month)
        with self.read() as db:
            budget = db.execute("SELECT cents FROM budgets WHERE month=?", (month,)).fetchone()
            # Competência pelo mês da compra; caixa pelo mês do recebimento.
            row = dict(
                db.execute(
                    """SELECT COALESCE(SUM(cost),0) spent,
                COALESCE(SUM(prize),0) prizes, COUNT(*) count,
                COALESCE(SUM(CASE WHEN prize IS NULL THEN 1 ELSE 0 END),0) pending
                FROM bets WHERE status='confirmed' AND paid_on LIKE ?""",
                    (month + "%",),
                ).fetchone()
            )
            row["received"] = db.execute(
                """SELECT COALESCE(SUM(received),0) FROM bets
                WHERE received_on LIKE ?""",
                (month + "%",),
            ).fetchone()[0]
            row["budget"] = budget[0] if budget else None
            row["remaining"] = None if budget is None else budget[0] - row["spent"]
            row["net"] = row["prizes"] - row["spent"]
            row["cash_net"] = row["received"] - row["spent"]
            row["roi"] = (100 * row["net"] / row["spent"]) if row["spent"] else None
            return row

    def set_budget(self, month, cents):
        month_key(month)
        if cents < 0:
            raise ValueError("Limite inválido.")
        with self.write() as db:
            spent = db.execute(
                """SELECT COALESCE(SUM(cost),0) FROM bets
                WHERE status='confirmed' AND paid_on LIKE ?""",
                (month + "%",),
            ).fetchone()[0]
            if cents < spent:
                raise ValueError("O limite não pode ser menor que o gasto já registrado no mês.")
            db.execute(
                "INSERT INTO budgets VALUES(?,?) ON CONFLICT(month) DO UPDATE SET cents=?",
                (month, cents, cents),
            )
            self.audit(db, "budget", {"month": month, "cents": cents})

    def create_bet(self, contest, value, note=""):
        if not 1 <= contest <= 2**31 - 1:
            raise ValueError("Informe um número de concurso positivo.")
        value = canonical(value)
        with self.write() as db:
            cursor = db.execute(
                """INSERT INTO bets(contest,numbers,created_at,note)
                VALUES(?,?,?,?)""",
                (contest, value, now(), note[:1000]),
            )
            ident = cursor.lastrowid
            self.audit(db, "draft_created", {"id": ident, "contest": contest, "numbers": value})
            return ident

    def confirm(self, ident, cost, paid_on, duplicate=False):
        paid_on = iso_date(paid_on)
        if paid_on > today().isoformat():
            raise ValueError("A data de compra não pode estar no futuro.")
        if cost <= 0:
            raise ValueError("O custo deve ser maior que zero.")
        with self.write() as db:
            bet = self.get(ident, db)
            if bet["status"] != "draft":
                raise ValueError("Esta aposta já foi confirmada ou cancelada.")
            contest = db.execute(
                "SELECT draw_date FROM contests WHERE number=?", (bet["contest"],)
            ).fetchone()
            if contest and paid_on > contest[0]:
                raise ValueError("A compra não pode ser posterior à data do sorteio registrado.")
            if (
                not duplicate
                and db.execute(
                    """SELECT 1 FROM bets WHERE contest=? AND numbers=?
                    AND status='confirmed'""",
                    (bet["contest"], bet["numbers"]),
                ).fetchone()
            ):
                raise ValueError(
                    "Jogo já registrado neste concurso. Confirme a compra duplicada se ocorreu."
                )
            month = paid_on[:7]
            budget = db.execute("SELECT cents FROM budgets WHERE month=?", (month,)).fetchone()
            if budget is None:
                raise ValueError("Defina o limite do mês da compra antes de confirmar.")
            spent = db.execute(
                """SELECT COALESCE(SUM(cost),0) FROM bets
                WHERE status='confirmed' AND paid_on LIKE ?""",
                (month + "%",),
            ).fetchone()[0]
            if spent + cost > budget[0]:
                raise ValueError(
                    "Esta compra ultrapassa o limite mensal. O registro não foi confirmado."
                )
            db.execute(
                "UPDATE bets SET status='confirmed',cost=?,paid_on=? WHERE id=?",
                (cost, paid_on, ident),
            )
            self.settle(db, bet["contest"])
            self.audit(
                db,
                "confirmed",
                {
                    "id": ident,
                    "cost": cost,
                    "paid_on": paid_on,
                    "duplicate_acknowledged": duplicate,
                },
            )

    def cancel(self, ident, reason):
        if not reason.strip():
            raise ValueError("Informe o motivo do cancelamento ou correção.")
        with self.write() as db:
            bet = self.get(ident, db)
            if bet["status"] == "cancelled":
                raise ValueError("Aposta já cancelada.")
            if bet["status"] == "confirmed" and bet["hits"] is not None:
                raise ValueError("Aposta com resultado apurado não pode ser cancelada.")
            db.execute("UPDATE bets SET status='cancelled' WHERE id=?", (ident,))
            self.audit(db, "cancelled", {"id": ident, "reason": reason[:1000], "before": bet})

    def save_contest(
        self, number, draw_date, value, prizes, source, reason="", *, _connection=None
    ):
        if not 1 <= number <= 2**31 - 1:
            raise ValueError("Informe um concurso positivo.")
        draw_date = iso_date(draw_date)
        if draw_date > today().isoformat():
            raise ValueError("Não registre resultado de sorteio futuro.")
        value = canonical(value)
        if not source.strip() or len(source) > 1000:
            raise ValueError("Informe a origem do resultado (até 1000 caracteres).")
        if len(prizes) != 5 or any(p is not None and p < 0 for p in prizes):
            raise ValueError("Premiação inválida.")
        with nullcontext(_connection) if _connection is not None else self.write() as db:
            old = db.execute("SELECT * FROM contests WHERE number=?", (number,)).fetchone()
            old = dict(old) if old else None
            if old and not reason.strip():
                raise ValueError("Informe o motivo da revisão do resultado.")
            if db.execute(
                """SELECT 1 FROM bets WHERE contest=? AND status='confirmed'
                AND paid_on>?""",
                (number, draw_date),
            ).fetchone():
                raise ValueError(
                    "Há aposta com compra posterior à data informada. Confira as datas."
                )
            revision = old["revision"] + 1 if old else 1
            db.execute(
                """INSERT INTO contests VALUES(?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(number) DO UPDATE SET draw_date=excluded.draw_date,
                numbers=excluded.numbers,source=excluded.source,revision=excluded.revision,
                p11=excluded.p11,p12=excluded.p12,p13=excluded.p13,p14=excluded.p14,p15=excluded.p15""",
                (number, draw_date, value, source.strip(), revision, *prizes),
            )
            self.settle(db, number)
            self.audit(
                db,
                "contest_revision",
                {
                    "before": old,
                    "number": number,
                    "draw_date": draw_date,
                    "numbers": value,
                    "prizes": prizes,
                    "source": source,
                    "revision": revision,
                    "reason": reason[:1000],
                },
            )

    def settle(self, db, contest):
        result = db.execute("SELECT * FROM contests WHERE number=?", (contest,)).fetchone()
        if result is None:
            return
        drawn = set(numbers(result["numbers"]))
        for bet in db.execute(
            "SELECT * FROM bets WHERE contest=? AND status='confirmed'", (contest,)
        ):
            hits = len(drawn.intersection(numbers(bet["numbers"])))
            prize = result[f"p{hits}"] if hits >= 11 else 0
            db.execute("UPDATE bets SET hits=?,prize=? WHERE id=?", (hits, prize, bet["id"]))

    def receive(self, ident, received_on):
        received_on = iso_date(received_on)
        if received_on > today().isoformat():
            raise ValueError("A data de recebimento não pode estar no futuro.")
        with self.write() as db:
            bet = self.get(ident, db)
            if bet["status"] != "confirmed" or bet["prize"] is None or bet["prize"] <= 0:
                raise ValueError("Esta aposta não possui prêmio positivo apurado.")
            if bet["received"] is not None:
                raise ValueError("O recebimento já foi registrado.")
            draw_date = db.execute(
                "SELECT draw_date FROM contests WHERE number=?", (bet["contest"],)
            ).fetchone()[0]
            if received_on < draw_date:
                raise ValueError("O recebimento não pode anteceder o sorteio.")
            db.execute(
                "UPDATE bets SET received=?,received_on=? WHERE id=?",
                (bet["prize"], received_on, ident),
            )
            self.audit(
                db, "prize_received", {"id": ident, "cents": bet["prize"], "date": received_on}
            )

    def receipt(self, ident, filename, media_type, original):
        with self.write() as db:
            bet = self.get(ident, db)
            db.execute(
                "UPDATE bets SET receipt=?,receipt_type=?,receipt_name=? WHERE id=?",
                (filename, media_type, original[:200], ident),
            )
            self.audit(db, "receipt", {"id": ident, "new": filename, "previous": bet["receipt"]})

    def contests(self, limit=None, offset=0, number=None):
        with self.read() as db:
            if number is not None:
                rows = db.execute("SELECT * FROM contests WHERE number=?", (number,))
            elif limit is not None:
                rows = db.execute(
                    "SELECT * FROM contests ORDER BY number DESC LIMIT ? OFFSET ?", (limit, offset)
                )
            else:
                rows = db.execute("SELECT * FROM contests ORDER BY number DESC")
            return [dict(r) for r in rows]

    def result_summary(self):
        with self.read() as db:
            return dict(
                db.execute("""SELECT COUNT(*) total, MIN(number) first, MAX(number) last,
                COALESCE(SUM(CASE WHEN p11 IS NULL OR p12 IS NULL OR p13 IS NULL
                OR p14 IS NULL OR p15 IS NULL THEN 1 ELSE 0 END),0) pending FROM contests""").fetchone()
            )

    def events(self):
        with self.read() as db:
            return [dict(r) for r in db.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 200")]
