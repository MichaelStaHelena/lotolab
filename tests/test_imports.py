import json
from urllib.error import HTTPError

import pytest

from lotolab import imports
from lotolab.store import Store

FIRST = "02 03 05 06 09 10 11 13 14 16 18 20 23 24 25"
SECOND = "01 04 05 06 07 09 11 12 13 15 16 19 20 23 24"
TEXT = f"Concurso: 2 | Data: 06/10/2003 | Números: {SECOND}\nConcurso: 1 | Data: 29/09/2003 | Números: {FIRST}\n"


def payload(number=1):
    return {
        "tipoJogo": "LOTOFACIL",
        "numero": number,
        "dataApuracao": "29/09/2003",
        "listaDezenas": FIRST.split(),
        "listaRateioPremio": [
            {"faixa": band, "descricaoFaixa": f"{16 - band} acertos", "valorPremio": value}
            for band, value in enumerate(["49765.82", "689.84", "10.00", "4.00", "2.00"], 1)
        ],
    }


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "data")


def test_parser_orders_user_format_and_detects_gaps_and_duplicates():
    records, info = imports.parse((TEXT + TEXT).encode(), "txt")
    assert [r.number for r in records] == [1, 2]
    assert info["out_of_order"] and info["repeated"] == 2
    assert info["gaps"] == []
    _, info = imports.parse(TEXT.replace("Concurso: 2", "Concurso: 4").encode(), "txt")
    assert info["gaps"] == [(2, 3)]
    assert imports.parse(TEXT.encode("cp1252"), "txt")[0] == records


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"<html>Erro</html>",
        TEXT.replace("29/09/2003", "31/02/2003").encode(),
        TEXT.replace("29/09/2003", "29/09/2999").encode(),
        TEXT.replace(FIRST, FIRST.replace("02", "03")).encode(),
        TEXT.encode() + f"Concurso: 1 | Data: 29/09/2003 | Números: {SECOND}".encode(),
    ],
)
def test_invalid_records_reject_whole_file(store, raw):
    with pytest.raises(ValueError):
        imports.prepare(store, raw, "txt", "Arquivo do usuário")
    assert store.contests() == []
    with store.read() as db:
        assert db.execute("SELECT COUNT(*) FROM result_imports").fetchone()[0] == 0


def test_preview_no_writes_and_commit_is_idempotent(store):
    ident, report = imports.prepare(store, TEXT.encode(), "txt", "Histórico enviado")
    assert report["inserted"] == 2
    assert store.contests() == []
    assert imports.get_preview(store, ident)["committed_at"] is None
    report = imports.commit(store, ident)
    assert report["inserted"] == 2
    event_count = len(store.events())
    assert imports.commit(store, ident) == report
    assert len(store.events()) == event_count
    assert imports.get_preview(store, ident)["committed_at"] is not None
    ident, report = imports.prepare(store, TEXT.encode(), "txt", "Reenvio")
    assert report["unchanged"] == 2
    imports.commit(store, ident)
    assert len(store.contests()) == 2
    assert all(c["revision"] == 1 for c in store.contests())


def test_prizes_merge_without_erasing_known_values_and_settle(store):
    store.set_budget("2003-09", 1000)
    bet = store.create_bet(1, FIRST)
    store.confirm(bet, 150, "2003-09-29")
    ident, _ = imports.prepare(store, TEXT.encode(), "txt", "TXT")
    imports.commit(store, ident)
    assert store.get(bet)["hits"] == 15
    assert store.get(bet)["prize"] is None
    ident, report = imports.prepare(store, json.dumps(payload()).encode(), "json", "JSON Caixa")
    assert report["updated"] == 1
    imports.commit(store, ident)
    assert store.get(bet)["prize"] == 4976582
    ident, report = imports.prepare(store, TEXT.encode(), "txt", "TXT novamente")
    imports.commit(store, ident)
    assert store.get(bet)["prize"] == 4976582
    assert store.contests(number=1)[0]["revision"] == 2


def test_conflicts_are_skipped_and_valid_results_are_imported(store):
    store.save_contest(1, "2003-09-29", SECOND, [100] * 5, "Existente")
    ident, report = imports.prepare(store, TEXT.encode(), "txt", "TXT")
    assert report["conflicts"][0]["number"] == 1
    assert report["inserted"] == 1
    imports.commit(store, ident)
    assert store.contests(number=1)[0]["numbers"] == SECOND
    assert store.contests(number=1)[0]["p15"] == 100
    assert len(store.contests()) == 2


def test_stale_preview_rechecks_database_and_never_overwrites(store):
    ident, _ = imports.prepare(store, TEXT.encode(), "txt", "TXT")
    store.save_contest(1, "2003-09-29", SECOND, [100] * 5, "Cadastrado depois da prévia")
    report = imports.commit(store, ident)
    assert len(report["conflicts"]) == 1
    assert store.contests(number=1)[0]["numbers"] == SECOND


def test_expired_preview_cannot_be_applied(store):
    ident, _ = imports.prepare(store, TEXT.encode(), "txt", "TXT")
    with store.write() as db:
        db.execute(
            "UPDATE result_imports SET created_at='2000-01-01T00:00:00+00:00' WHERE id=?", (ident,)
        )
    with pytest.raises(ValueError, match="expirou"):
        imports.commit(store, ident)
    assert store.contests() == []


def test_commit_rolls_back_all_results_on_failure(store, monkeypatch):
    ident, _ = imports.prepare(store, TEXT.encode(), "txt", "TXT")
    original = store.save_contest

    def fail_second(number, *args, **kwargs):
        if number == 2:
            raise RuntimeError("falha simulada")
        return original(number, *args, **kwargs)

    monkeypatch.setattr(store, "save_contest", fail_second)
    with pytest.raises(RuntimeError):
        imports.commit(store, ident)
    assert store.contests() == []
    assert store.events() == []
    assert imports.get_preview(store, ident)["committed_at"] is None


def test_json_prize_validation_and_known_prize_conflict(store):
    item = payload()
    assert imports.parse(json.dumps(item).encode(), "json")[0][0].prizes == (
        200,
        400,
        1000,
        68984,
        4976582,
    )
    item["listaRateioPremio"][0]["descricaoFaixa"] = "14 acertos"
    with pytest.raises(ValueError, match="Descrição"):
        imports.parse(json.dumps(item).encode(), "json")
    store.save_contest(1, "2003-09-29", FIRST, [200, 400, 1000, 68984, 1], "Existente")
    _, report = imports.prepare(store, json.dumps(payload()).encode(), "json", "Caixa")
    assert report["conflicts"][0]["reason"] == "Premiação divergente."


def test_caixa_denial_does_not_create_results(store, monkeypatch):
    def denied(*args, **kwargs):
        raise HTTPError(imports.CAIXA_URL, 403, "Forbidden", {}, None)

    monkeypatch.setattr(imports, "urlopen", denied)
    with pytest.raises(ValueError, match="HTTP 403"):
        imports.fetch_caixa(1)
    assert store.contests() == []


def test_same_date_is_reported_without_inventing_correction():
    text = TEXT.replace("06/10/2003", "29/09/2003")
    _, info = imports.parse(text.encode(), "txt")
    assert info["date_duplicates"] == [{"date": "2003-09-29", "numbers": [1, 2]}]


def test_large_gap_does_not_allocate_full_range():
    text = TEXT.replace("Concurso: 2", "Concurso: 2147483647")
    _, info = imports.parse(text.encode(), "txt")
    assert info["gaps"] == [(2, 2147483646)]
