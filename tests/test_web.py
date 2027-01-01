import re

import pytest
from fastapi.testclient import TestClient

from lotolab.security import password_hash
from lotolab.web import MAX_UPLOAD, create_app

VALID = " ".join(map(str, range(1, 16)))


@pytest.fixture(scope="module")
def encoded():
    return password_hash("senha longa de teste")


@pytest.fixture
def client(tmp_path, encoded):
    return TestClient(
        create_app(data_dir=tmp_path, secret="s" * 64, password_hash=encoded, insecure_cookie=True)
    )


def token(client, url="/"):
    page = client.get(url)
    assert page.status_code == 200
    return re.search(r'name="csrf" value="([^"]+)"', page.text)[1]


def login(client):
    csrf = token(client, "/login")
    response = client.post("/login", data={"csrf": csrf, "password": "senha longa de teste"})
    assert response.status_code == 200
    assert "Adicionar jogo" in response.text
    return token(client)


def test_private_pages_files_and_export_require_login(client):
    for url in ["/", "/resultados", "/auditoria", "/exportar.csv", "/apostas/1/comprovante"]:
        assert client.get(url, follow_redirects=False).headers["location"] == "/login"
    assert client.get("/health").json() == {"status": "ok"}


def test_csrf_and_invalid_credentials(client):
    assert client.post("/login", data={"password": "anything"}).status_code == 403
    csrf = token(client, "/login")
    assert "Senha incorreta" in client.post("/login", data={"csrf": csrf, "password": "wrong"}).text
    login(client)
    assert (
        client.post("/actions/budget", data={"month": "2026-12", "amount": "100"}).status_code
        == 403
    )


def test_complete_flow_and_private_receipt(client):
    csrf = login(client)
    assert (
        client.post(
            "/actions/budget", data={"csrf": csrf, "month": "2026-12", "amount": "10"}
        ).status_code
        == 200
    )
    response = client.post(
        "/actions/create",
        data={"csrf": csrf, "contest": 1, "numbers": VALID, "note": "<script>alert(1)</script>"},
    )
    assert "&lt;script&gt;" in response.text
    assert "Nenhum gasto registrado" in response.text
    response = client.post(
        "/actions/confirm", data={"csrf": csrf, "id": 1, "cost": "3,50", "paid_on": "2026-12-01"}
    )
    assert "Aguardando cadastro" in response.text
    response = client.post(
        "/actions/receipt",
        data={"csrf": csrf, "id": 1},
        files={"receipt": ("recibo.pdf", b"%PDF-1.4 test", "application/pdf")},
    )
    assert "Baixar comprovante" in response.text
    receipt = client.get("/apostas/1/comprovante")
    assert receipt.content == b"%PDF-1.4 test"
    assert "attachment" in receipt.headers["content-disposition"]
    assert receipt.headers["cache-control"] == "no-store"
    result = {
        "csrf": csrf,
        "contest": 1,
        "draw_date": "2026-12-01",
        "numbers": VALID,
        "p15": "100",
        "source": "Portal Caixa",
    }
    assert "Resultado salvo" in client.post("/actions/result", data=result).text
    assert "15 acertos" in client.get("/apostas/1").text
    assert (
        "Recebimento registrado"
        in client.post(
            "/actions/receive", data={"csrf": csrf, "id": 1, "received_on": "2026-12-02"}
        ).text
    )
    export = client.get("/exportar.csv?month=2026-12")
    assert "350;15;10000;10000" in export.text
    assert "<script>" not in export.text
    assert client.get("/resultados").status_code == 200
    assert client.get("/auditoria").status_code == 200
    client.post("/actions/logout", data={"csrf": csrf})
    assert client.get("/apostas/1/comprovante", follow_redirects=False).status_code == 303


def test_invalid_forms_and_uploads_do_not_change_state(client):
    csrf = login(client)
    response = client.post("/actions/create", data={"csrf": csrf, "contest": "x", "numbers": VALID})
    assert response.status_code == 200
    assert client.app.state.store.list_bets() == []
    client.post("/actions/create", data={"csrf": csrf, "contest": 1, "numbers": VALID})
    response = client.post(
        "/actions/receipt",
        data={"csrf": csrf, "id": 1},
        files={"receipt": ("a.html", b"<html>bad</html>", "image/png")},
    )
    assert "Formato não reconhecido" in response.text
    response = client.post(
        "/actions/receipt",
        data={"csrf": csrf, "id": 1},
        files={"receipt": ("a.pdf", b"%PDF-" + b"a" * MAX_UPLOAD, "application/pdf")},
    )
    assert "até 5 MiB" in response.text
    assert client.app.state.store.get(1)["receipt"] is None


def test_login_rate_limit(client):
    csrf = token(client, "/login")
    for _ in range(5):
        assert client.post("/login", data={"csrf": csrf, "password": "wrong"}).status_code == 200
    assert client.post("/login", data={"csrf": csrf, "password": "wrong"}).status_code == 429


def test_config_required(tmp_path, monkeypatch):
    monkeypatch.delenv("LOTOLAB_SECRET", raising=False)
    monkeypatch.delenv("LOTOLAB_PASSWORD_HASH", raising=False)
    with pytest.raises(RuntimeError):
        create_app(data_dir=tmp_path)


def test_no_csrf_session_cannot_be_bypassed_with_placeholder(client):
    assert client.post("/login", data={"csrf": "!", "password": "wrong"}).status_code == 403


def test_body_limit_applies_to_streamed_input(client):
    login(client)
    response = client.post(
        "/actions/create",
        content=iter([b"x" * (MAX_UPLOAD + 256 * 1024)]),
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 413
    assert client.app.state.store.list_bets() == []


def test_secure_cookie_and_unknown_host(tmp_path, encoded):
    app = create_app(
        data_dir=tmp_path, secret="s" * 64, password_hash=encoded, insecure_cookie=False
    )
    with TestClient(app, base_url="https://localhost") as client:
        response = client.get("/login")
        assert "; secure" in response.headers["set-cookie"].lower()
        assert "httponly" in response.headers["set-cookie"].lower()
        assert client.get("/", headers={"host": "attacker.example"}).status_code == 400


def test_extreme_numeric_inputs_are_rejected_without_server_error(client):
    csrf = login(client)
    response = client.post(
        "/actions/create", data={"csrf": csrf, "contest": "9" * 100, "numbers": VALID}
    )
    assert response.status_code == 200
    assert client.app.state.store.list_bets() == []
    assert client.get("/apostas/" + "9" * 100).status_code == 404


def test_historical_import_preview_confirmation_and_raw_file(client):
    csrf = login(client)
    historical = f"Concurso: 1 | Data: 29/09/2003 | Números: {VALID}\n"
    response = client.post(
        "/actions/import-preview",
        data={"csrf": csrf, "text": historical, "format": "txt", "source": "Arquivo enviado"},
    )
    assert "Confira antes de importar" in response.text
    assert client.app.state.store.contests() == []
    ident = re.search(r'name="import_id" value="([^"]+)"', response.text)[1]
    assert client.get(f"/importacoes/{ident}/arquivo").content == historical.strip().encode()
    assert client.post("/actions/import-commit", data={"import_id": ident}).status_code == 403
    response = client.post("/actions/import-commit", data={"csrf": csrf, "import_id": ident})
    assert "Importação concluída" in response.text
    assert len(client.app.state.store.contests()) == 1
    response = client.post(
        "/actions/import-preview",
        data={"csrf": csrf, "format": "txt", "source": "Arquivo"},
        files={"file": ("resultados.txt", historical.encode(), "text/plain")},
    )
    assert "Já cadastrados e iguais" in response.text
    assert client.get("/resultados?contest=1").status_code == 200
    client.post("/actions/logout", data={"csrf": csrf})
    for url in [f"/importacoes/{ident}", f"/importacoes/{ident}/arquivo"]:
        assert client.get(url, follow_redirects=False).status_code == 303


def test_invalid_import_has_no_partial_results(client):
    csrf = login(client)
    historical = f"Concurso: 1 | Data: 29/09/2003 | Números: {VALID}\nlinha inválida"
    response = client.post(
        "/actions/import-preview",
        data={"csrf": csrf, "format": "txt", "source": "Arquivo", "text": historical},
    )
    assert "Linha 2" in response.text
    assert client.app.state.store.contests() == []


def test_results_are_paginated_and_searchable(client):
    from lotolab import imports

    store = client.app.state.store
    text = "\n".join(f"Concurso: {n} | Data: 29/09/2003 | Números: {VALID}" for n in range(1, 52))
    ident, _ = imports.prepare(store, text.encode(), "txt", "Teste de paginação")
    imports.commit(store, ident)
    login(client)
    response = client.get("/resultados")
    assert "Concurso 51</h2>" in response.text
    assert "Concurso 1</h2>" not in response.text
    assert "Mais antigos" in response.text
    response = client.get("/resultados?page=2")
    assert "Concurso 1</h2>" in response.text
    assert "Concurso 51</h2>" not in response.text
    assert "Concurso 1</h2>" in client.get("/resultados?contest=1").text


def test_caixa_query_failure_is_visible_and_preserves_results(client, monkeypatch):
    from lotolab import imports

    def denied(number):
        raise ValueError("Caixa indisponível (HTTP 403)")

    monkeypatch.setattr(imports, "fetch_caixa", denied)
    csrf = login(client)
    response = client.post("/actions/caixa", data={"csrf": csrf, "contest": "1"})
    assert "HTTP 403" in response.text
    assert client.app.state.store.contests() == []
