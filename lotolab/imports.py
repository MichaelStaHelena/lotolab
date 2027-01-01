"""Importação de resultados: validação, prévia persistida e confirmação idempotente."""

import hashlib
import json
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import pairwise
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .domain import canonical, money, today
from .store import now

MAX_IMPORT = 5 * 1024 * 1024
MAX_RECORDS = 10_000
CAIXA_URL = "https://servicebus2.caixa.gov.br/portaldeloterias/api/lotofacil"
LINE = re.compile(
    r"Concurso:\s*(\d+)\s*\|\s*Data:\s*(\d{2}/\d{2}/\d{4})\s*\|\s*N[úu]meros:\s*(.+)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Result:
    number: int
    draw_date: str
    numbers: str
    prizes: tuple = (None,) * 5


def br_date(value):
    try:
        parsed = datetime.strptime(value, "%d/%m/%Y").date()
        if parsed > today():
            raise ValueError("Resultado com data futura.")
        return parsed.isoformat()
    except (ValueError, TypeError):
        raise ValueError("Data inválida ou futura; use DD/MM/AAAA.") from None


def checked_number(value):
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]{1,10}", str(value)):
        raise ValueError("Número de concurso inválido.")
    number = int(value)
    if not 1 <= number <= 2**31 - 1:
        raise ValueError("Número de concurso inválido.")
    return number


def parse_caixa(payload):
    if not isinstance(payload, dict) or payload.get("tipoJogo") != "LOTOFACIL":
        raise ValueError("O JSON deve ser um resultado de Lotofácil do portal da Caixa.")
    number = checked_number(payload.get("numero"))
    values = payload.get("listaDezenas")
    if not isinstance(values, list) or any(not isinstance(n, str) for n in values):
        raise ValueError("JSON sem lista de dezenas válida.")
    value = canonical(" ".join(values))
    date = br_date(payload.get("dataApuracao"))
    prizes = [None] * 5
    rates = payload.get("listaRateioPremio")
    if rates is None:
        rates = []
    if not isinstance(rates, list):
        raise ValueError("Lista de premiação inválida.")  # noqa: TRY004 — contrato de validação
    seen = set()
    for rate in rates:
        if not isinstance(rate, dict):
            raise ValueError("Faixa de premiação inválida.")  # noqa: TRY004 — contrato de validação
        band = rate.get("faixa")
        if type(band) is not int or band not in range(1, 6) or band in seen:
            raise ValueError("Faixa de premiação desconhecida ou repetida.")
        seen.add(band)
        hit = 16 - band
        if str(rate.get("descricaoFaixa", "")).strip().lower() != f"{hit} acertos":
            raise ValueError("Descrição da premiação diverge da faixa esperada.")
        raw = rate.get("valorPremio")
        if raw is not None:
            prizes[hit - 11] = money(str(raw))
    return Result(number, date, value, tuple(prizes))


def parse(raw: bytes, format: str):
    if not raw or len(raw) > MAX_IMPORT:
        raise ValueError("Envie um arquivo não vazio com até 5 MiB.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = raw.decode("cp1252")
        except UnicodeDecodeError:
            raise ValueError("Codificação não reconhecida. Salve o arquivo como UTF-8.") from None
    if format == "json":
        try:
            payload = json.loads(text, parse_float=Decimal)
        except (ValueError, RecursionError):
            raise ValueError("JSON inválido.") from None
        items = payload if isinstance(payload, list) else [payload]
        if not 1 <= len(items) <= MAX_RECORDS:
            raise ValueError("Quantidade de concursos inválida.")
        records = [parse_caixa(item) for item in items]
    elif format == "txt":
        records = []
        for index, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            match = LINE.fullmatch(line.strip())
            if not match:
                raise ValueError(f"Linha {index}: formato não reconhecido.")
            try:
                number, date, values = match.groups()
                records.append(Result(checked_number(number), br_date(date), canonical(values)))
            except ValueError as error:
                raise ValueError(f"Linha {index}: {error}") from None
            if len(records) > MAX_RECORDS:
                raise ValueError("O limite é de 10.000 concursos por importação.")
    else:
        raise ValueError("Use o formato TXT ou JSON Caixa.")
    if not records:
        raise ValueError("Nenhum concurso encontrado.")
    unique = {}
    repeated = 0
    for record in records:
        if record.number in unique:
            if unique[record.number] != record:
                raise ValueError(
                    f"Concurso {record.number} repetido com dados divergentes no arquivo."
                )
            repeated += 1
        unique[record.number] = record
    ordered = sorted(unique.values(), key=lambda r: r.number)
    out_of_order = [r.number for r in records] != sorted(r.number for r in records)
    # Intervalos, sem expandir enormes lacunas em listas de inteiros.
    gaps = [(a.number + 1, b.number - 1) for a, b in pairwise(ordered) if b.number > a.number + 1]
    dates = {}
    for record in ordered:
        dates.setdefault(record.draw_date, []).append(record.number)
    date_duplicates = [
        {"date": date, "numbers": ids} for date, ids in dates.items() if len(ids) > 1
    ]
    date_reversals = [b.number for a, b in pairwise(ordered) if b.draw_date < a.draw_date]
    return ordered, {
        "total": len(ordered),
        "first": ordered[0].number,
        "last": ordered[-1].number,
        "repeated": repeated,
        "out_of_order": out_of_order,
        "gaps": gaps,
        "date_duplicates": date_duplicates,
        "date_reversals": date_reversals,
    }


def plan(db, records, info):
    report = {**info, "inserted": 0, "updated": 0, "unchanged": 0, "conflicts": []}
    writes = []
    for item in records:
        old = db.execute("SELECT * FROM contests WHERE number=?", (item.number,)).fetchone()
        if old and (old["draw_date"] != item.draw_date or old["numbers"] != item.numbers):
            report["conflicts"].append(
                {"number": item.number, "reason": "Data ou dezenas divergentes."}
            )
            continue
        if db.execute(
            """SELECT 1 FROM bets WHERE contest=? AND status='confirmed' AND paid_on>?""",
            (item.number, item.draw_date),
        ).fetchone():
            report["conflicts"].append(
                {"number": item.number, "reason": "Compra posterior ao sorteio."}
            )
            continue
        merged = list(item.prizes)
        if old:
            existing = [old[f"p{hit}"] for hit in range(11, 16)]
            if any(
                a is not None and b is not None and a != b for a, b in zip(existing, item.prizes)
            ):
                report["conflicts"].append(
                    {"number": item.number, "reason": "Premiação divergente."}
                )
                continue
            merged = [a if b is None else b for a, b in zip(existing, item.prizes)]
            if merged == existing:
                report["unchanged"] += 1
                continue
        report["updated" if old else "inserted"] += 1
        writes.append((item, merged))
    return report, writes


def prepare(store, raw, format, source):
    source = source.strip()
    if not source or len(source) > 1000:
        raise ValueError("Informe a origem do arquivo, com até 1000 caracteres.")
    records, info = parse(raw, format)
    ident = secrets.token_hex(24)
    digest = hashlib.sha256(raw).hexdigest()
    with store.write() as db:
        report, _ = plan(db, records, info)
        db.execute(
            "INSERT INTO result_imports(id,created_at,source,format,digest,raw) VALUES(?,?,?,?,?,?)",
            (ident, now(), source, format, digest, raw),
        )
    return ident, report


def get_preview(store, ident):
    with store.read() as db:
        row = db.execute("SELECT * FROM result_imports WHERE id=?", (ident,)).fetchone()
        if row is None:
            raise ValueError("Importação não encontrada.")
        if row["committed_at"]:
            report = json.loads(row["report"])
        else:
            records, info = parse(row["raw"], row["format"])
            report, _ = plan(db, records, info)
        return {
            "id": ident,
            "source": row["source"],
            "format": row["format"],
            "digest": row["digest"],
            "committed_at": row["committed_at"],
            "report": report,
        }


def commit(store, ident):
    with store.write() as db:
        row = db.execute("SELECT * FROM result_imports WHERE id=?", (ident,)).fetchone()
        if row is None:
            raise ValueError("Importação não encontrada.")
        if row["committed_at"]:
            return json.loads(row["report"])
        if datetime.fromisoformat(row["created_at"]) < datetime.now(UTC) - timedelta(hours=24):
            raise ValueError("A prévia expirou. Envie o arquivo novamente.")
        records, info = parse(row["raw"], row["format"])
        # Reavaliar dentro da transação: a base pode ter mudado desde a prévia.
        report, writes = plan(db, records, info)
        for item, prizes in writes:
            store.save_contest(
                item.number,
                item.draw_date,
                item.numbers,
                prizes,
                row["source"],
                f"Importação {ident}: completar dados ausentes",
                _connection=db,
            )
        db.execute(
            "UPDATE result_imports SET committed_at=?,report=? WHERE id=?",
            (now(), json.dumps(report, ensure_ascii=False), ident),
        )
        store.audit(
            db,
            "results_imported",
            {"id": ident, "digest": row["digest"], "source": row["source"], "report": report},
        )
        return report


def fetch_caixa(number=None):
    url = CAIXA_URL if number is None else f"{CAIXA_URL}/{checked_number(number)}"
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "LotoLab/0.1"})
    try:
        with urlopen(request, timeout=15) as response:
            raw = response.read(MAX_IMPORT + 1)
    except HTTPError as error:
        if error.code == 403:
            raise ValueError(
                "A Caixa recusou a consulta deste servidor (HTTP 403). "
                "Use a importação de arquivo ou o cadastro manual."
            ) from None
        raise ValueError(
            f"Consulta Caixa indisponível (HTTP {error.code}). Tente depois."
        ) from None
    except (URLError, TimeoutError, OSError):
        raise ValueError(
            "Não foi possível consultar a Caixa. Tente novamente mais tarde."
        ) from None
    records, _ = parse(raw, "json")
    if len(records) != 1 or (number is not None and records[0].number != int(number)):
        raise ValueError("A Caixa retornou um concurso diferente do solicitado.")
    return raw, url
