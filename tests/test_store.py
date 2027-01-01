from concurrent.futures import ThreadPoolExecutor

import pytest

from lotolab.__main__ import backup, restore
from lotolab.store import Store

VALID = " ".join(map(str, range(1, 16)))
DATE = "2026-12-01"


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "data")


def add(store, values=VALID, cost=350):
    ident = store.create_bet(1, values)
    store.confirm(ident, cost, DATE, duplicate=True)
    return ident


def test_draft_does_not_spend_and_confirmation_is_single(store):
    ident = store.create_bet(1, VALID)
    assert store.summary("2026-12")["spent"] == 0
    with pytest.raises(ValueError, match="Defina"):
        store.confirm(ident, 350, DATE)
    store.set_budget("2026-12", 350)
    store.confirm(ident, 350, DATE)
    with pytest.raises(ValueError, match="já foi"):
        store.confirm(ident, 350, DATE)
    assert store.summary("2026-12")["spent"] == 350
    assert store.summary("2026-11")["roi"] is None


def test_budget_confirmation_serializes_concurrent_writers(store):
    store.set_budget("2026-12", 350)
    ids = [store.create_bet(1, VALID) for _ in range(2)]

    def confirm(ident):
        try:
            store.confirm(ident, 350, DATE, duplicate=True)
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(confirm, ids)) == [False, True]
    assert store.summary("2026-12")["spent"] == 350


def test_real_duplicate_requires_acknowledgement(store):
    store.set_budget("2026-12", 1000)
    add(store)
    ident = store.create_bet(1, VALID)
    with pytest.raises(ValueError, match="duplicada"):
        store.confirm(ident, 350, DATE)
    store.confirm(ident, 350, DATE, duplicate=True)
    assert store.summary("2026-12")["spent"] == 700


@pytest.mark.parametrize("hits", [10, 11, 12, 13, 14, 15])
def test_settlement_each_prize_band(store, hits):
    store.set_budget("2026-12", 1000)
    game = " ".join(map(str, list(range(1, hits + 1)) + list(range(16, 16 + 15 - hits))))
    ident = add(store, game)
    store.save_contest(1, DATE, VALID, [700, 1400, 3500, 50000, 1000000], "Caixa")
    bet = store.get(ident)
    assert bet["hits"] == hits
    assert bet["prize"] == ({10: 0, 11: 700, 12: 1400, 13: 3500, 14: 50000, 15: 1000000}[hits])


def test_pending_prize_revision_and_cash_are_distinct(store):
    store.set_budget("2026-12", 1000)
    ident = add(store)
    store.save_contest(1, DATE, VALID, [None] * 5, "Caixa")
    assert store.get(ident)["hits"] == 15
    assert store.get(ident)["prize"] is None
    with pytest.raises(ValueError, match="motivo"):
        store.save_contest(1, DATE, VALID, [0, 0, 0, 0, 1000], "Caixa")
    store.save_contest(1, DATE, VALID, [0, 0, 0, 0, 1000], "Caixa", "Premiação publicada")
    store.receive(ident, "2026-12-02")
    with pytest.raises(ValueError, match="já foi"):
        store.receive(ident, "2026-12-02")
    store.save_contest(1, DATE, VALID, [0, 0, 0, 0, 1200], "Caixa", "Correção oficial")
    assert store.get(ident)["prize"] == 1200
    assert store.get(ident)["received"] == 1000
    assert store.summary("2026-12")["net"] == 850
    assert store.summary("2026-12")["cash_net"] == 650
    assert len([e for e in store.events() if e["action"] == "contest_revision"]) == 3


def test_result_before_confirmation_and_budget_month(store):
    store.set_budget("2026-12", 350)
    store.save_contest(1, DATE, VALID, [0, 0, 0, 0, 1000], "Caixa")
    ident = add(store)
    assert store.get(ident)["prize"] == 1000
    with pytest.raises(ValueError):
        store.cancel(ident, "não pode liberar orçamento após apuração")
    with pytest.raises(ValueError):
        store.set_budget("2026-12", 100)


def test_cancel_requires_reason_and_preserves_audit(store):
    store.set_budget("2026-12", 350)
    ident = add(store)
    with pytest.raises(ValueError):
        store.cancel(ident, "")
    store.cancel(ident, "Compra cadastrada por engano")
    assert store.summary("2026-12")["spent"] == 0
    event = next(e for e in store.events() if e["action"] == "cancelled")
    assert '"cost": 350' in event["payload"]


def test_backup_restore_includes_receipts_and_rejects_overwrite(store, tmp_path):
    store.set_budget("2026-12", 1000)
    ident = add(store)
    folder = store.directory / "receipts"
    folder.mkdir()
    (folder / "test.pdf").write_bytes(b"%PDF-1.4 test")
    store.receipt(ident, "test.pdf", "application/pdf", "test.pdf")
    snapshot = backup(store.directory, tmp_path / "backups")
    destination = restore(snapshot, tmp_path / "restored")
    restored = Store(destination)
    assert restored.summary("2026-12")["spent"] == 350
    assert (destination / "receipts/test.pdf").read_bytes().startswith(b"%PDF")
    with pytest.raises(ValueError):
        restore(snapshot, destination)


def test_invalid_dates_and_result_revision_roll_back(store):
    store.set_budget("2026-12", 1000)
    ident = add(store)
    with pytest.raises(ValueError):
        store.confirm(store.create_bet(2, VALID), 350, "2999-01-01")
    with pytest.raises(ValueError, match="posterior"):
        store.save_contest(1, "2026-11-30", VALID, [0] * 5, "Caixa")
    assert store.contests() == []
    assert store.get(ident)["hits"] is None
    store.save_contest(1, DATE, VALID, [0, 0, 0, 0, 1000], "Caixa")
    with pytest.raises(ValueError):
        store.receive(ident, "2026-11-30")
    assert store.get(ident)["received"] is None


def test_restore_rejects_missing_receipt(store, tmp_path):
    ident = store.create_bet(1, VALID)
    store.receipt(ident, "missing.pdf", "application/pdf", "recibo.pdf")
    snapshot = backup(store.directory, tmp_path / "backups")
    with pytest.raises(ValueError, match="incompleto"):
        restore(snapshot, tmp_path / "restored")
