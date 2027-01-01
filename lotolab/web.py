import csv
import io
import os
import secrets
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import imports
from .domain import money, month_key, reais, today
from .security import verify_password
from .store import Store

ROOT = Path(__file__).parent
MAX_UPLOAD = 5 * 1024 * 1024


class BodyLimit:
    """Limita o corpo mesmo sem Content-Length, antes de processar multipart."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        chunks = []
        count = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            count += len(message.get("body", b""))
            if count > MAX_UPLOAD + 128 * 1024:
                response = HTMLResponse(
                    "<h1>Envio muito grande</h1><p>O comprovante deve ter até 5 MiB.</p>"
                    '<a href="/">Voltar</a>',
                    status_code=413,
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
                )
                return await response(scope, receive, send)
            chunks.append(message)
            if not message.get("more_body", False):
                break
        pending = iter(chunks)

        async def buffered_receive():
            try:
                return next(pending)
            except StopIteration:
                return await receive()

        await self.app(scope, buffered_receive, send)


def create_app(*, data_dir=None, secret=None, password_hash=None, insecure_cookie=None):
    secret = secret or os.getenv("LOTOLAB_SECRET", "")
    encoded = password_hash or os.getenv("LOTOLAB_PASSWORD_HASH", "")
    if len(secret) < 32 or not encoded.startswith("pbkdf2_sha256$"):
        raise RuntimeError(
            "Configure LOTOLAB_SECRET (mínimo 32 caracteres) e LOTOLAB_PASSWORD_HASH."
        )
    if insecure_cookie is None:
        insecure_cookie = os.getenv("LOTOLAB_INSECURE_COOKIE", "false").lower() == "true"
    store = Store(data_dir or os.getenv("LOTOLAB_DATA_DIR", "./data"))
    uploads = store.directory / "receipts"
    uploads.mkdir(mode=0o700, exist_ok=True)
    app = FastAPI(title="LotoLab — Minhas apostas", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store
    templates = Jinja2Templates(directory=ROOT / "templates")
    templates.env.filters["reais"] = reais
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
    # Um único worker: bloqueio curto por origem e proteção global contra tentativas.
    attempts = {}
    last_caixa_query = 0.0

    def redirect(request, message, *, error=False, target="/"):
        request.session["flash"] = {"text": message, "error": error}
        return RedirectResponse(target, status_code=303)

    def render(request, template, **context):
        csrf = request.session.setdefault("csrf", secrets.token_urlsafe(32))
        return templates.TemplateResponse(
            request=request,
            name=template,
            context={
                "csrf": csrf,
                "today": today().isoformat(),
                "flash": request.session.pop("flash", None),
                **context,
            },
        )

    async def form_data(request):
        form = await request.form(max_files=1, max_fields=25, max_part_size=MAX_UPLOAD)
        token = str(form.get("csrf", ""))
        expected = request.session.get("csrf")
        if not expected or not secrets.compare_digest(token, expected):
            raise HTTPException(403, "Sessão expirada. Atualize a página e tente novamente.")
        return form

    @app.middleware("http")
    async def protect(request, call_next):
        public = request.url.path in ("/login", "/health") or request.url.path.startswith(
            "/static/"
        )
        if not public and not request.session.get("authenticated"):
            response = RedirectResponse("/login", status_code=303)
        else:
            response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; img-src 'self'; "
            "frame-ancestors 'none'; form-action 'self'; base-uri 'none'; object-src 'none'"
        )
        if not insecure_cookie:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    app.add_middleware(BodyLimit)
    app.add_middleware(
        SessionMiddleware,
        secret_key=secret,
        same_site="strict",
        https_only=not insecure_cookie,
        max_age=8 * 3600,
        session_cookie="lotolab",
    )
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=[
            h.strip()
            for h in os.getenv("LOTOLAB_HOSTS", "localhost,127.0.0.1,[::1],testserver").split(",")
        ],
    )

    @app.exception_handler(HTTPException)
    async def http_error(request, error):
        return HTMLResponse(
            f"<h1>Não foi possível concluir ({error.status_code})</h1>"
            "<p>Atualize a página e tente novamente. Envios devem ter até 5 MiB.</p>"
            '<a href="/">Voltar</a>',
            status_code=error.status_code,
        )

    @app.get("/health")
    async def health():
        with store.read() as db:
            db.execute("SELECT 1")
        return {"status": "ok"}

    @app.get("/login")
    async def login_page(request: Request):
        return render(request, "login.html")

    @app.post("/login")
    async def login(request: Request):
        form = await form_data(request)
        key = request.client.host if request.client else "unknown"
        current = time.monotonic()
        for attempt_key in list(attempts):
            attempts[attempt_key] = [t for t in attempts[attempt_key] if current - t < 300]
            if not attempts[attempt_key]:
                del attempts[attempt_key]
        recent = attempts.get(key, [])
        total = sum(map(len, attempts.values()))
        if len(recent) >= 5 or total >= 30:
            return HTMLResponse("Muitas tentativas. Aguarde cinco minutos.", status_code=429)
        if not verify_password(str(form.get("password", ""))[:1024], encoded):
            attempts.setdefault(key, []).append(current)
            return redirect(request, "Senha incorreta.", error=True, target="/login")
        attempts.pop(key, None)
        request.session.clear()
        request.session.update(authenticated=True, csrf=secrets.token_urlsafe(32))
        return RedirectResponse("/", status_code=303)

    @app.get("/")
    async def home(request: Request):
        month = request.query_params.get("month", today().strftime("%Y-%m"))
        try:
            month_key(month)
        except ValueError:
            month = today().strftime("%Y-%m")
        return render(
            request,
            "home.html",
            month=month,
            summary=store.summary(month),
            bets=store.list_bets(),
        )

    @app.get("/apostas/{ident}")
    async def detail(request: Request, ident: int):
        try:
            bet = store.get(ident)
        except ValueError:
            raise HTTPException(404) from None
        return render(request, "detail.html", bet=bet)

    @app.get("/resultados")
    async def results(request: Request):
        try:
            page = max(1, min(1000000, int(request.query_params.get("page", "1"))))
            search = request.query_params.get("contest", "").strip()
            number = imports.checked_number(search) if search else None
        except ValueError:
            return redirect(
                request, "Informe um concurso ou página válido.", error=True, target="/resultados"
            )
        summary = store.result_summary()
        return render(
            request,
            "results.html",
            contests=store.contests(50, (page - 1) * 50, number),
            page=page,
            search=search,
            result_summary=summary,
            has_next=number is None and page * 50 < summary["total"],
        )

    @app.get("/importacoes/{ident}")
    async def preview(request: Request, ident: str):
        try:
            item = await run_in_threadpool(imports.get_preview, store, ident)
        except ValueError:
            raise HTTPException(404) from None
        return render(request, "import.html", item=item, report=item["report"])

    @app.get("/importacoes/{ident}/arquivo")
    async def raw_import(ident: str):
        with store.read() as db:
            row = db.execute(
                "SELECT raw,format FROM result_imports WHERE id=?", (ident,)
            ).fetchone()
        if row is None:
            raise HTTPException(404)
        return Response(
            row["raw"],
            media_type="application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="resultados.{row["format"]}"'},
        )

    @app.get("/auditoria")
    async def audit(request: Request):
        return render(request, "audit.html", events=store.events())

    @app.post("/actions/{action}")
    async def action(request: Request, action: str):
        nonlocal last_caixa_query
        form = await form_data(request)
        target = "/"
        try:
            match action:
                case "import-preview":
                    target = "/resultados"
                    upload = form.get("file")
                    text = str(form.get("text", "")).strip()
                    has_file = hasattr(upload, "read") and bool(upload.filename)
                    if bool(text) == has_file:
                        raise ValueError(
                            "Escolha um arquivo ou cole o texto, usando apenas uma opção."
                        )
                    if has_file:
                        raw = await upload.read(imports.MAX_IMPORT + 1)
                        await upload.close()
                    else:
                        raw = text.encode("utf-8")
                    ident, _ = await run_in_threadpool(
                        imports.prepare,
                        store,
                        raw,
                        str(form.get("format", "txt")),
                        str(form.get("source", "")),
                    )
                    return RedirectResponse(f"/importacoes/{ident}", status_code=303)
                case "import-commit":
                    target = "/resultados"
                    ident = str(form.get("import_id", ""))
                    await run_in_threadpool(imports.commit, store, ident)
                    return redirect(
                        request,
                        "Importação concluída. Confira o resumo e as divergências.",
                        target=f"/importacoes/{ident}",
                    )
                case "caixa":
                    target = "/resultados"
                    current = time.monotonic()
                    if current - last_caixa_query < 20:
                        raise ValueError("Aguarde 20 segundos entre consultas à Caixa.")
                    raw_number = str(form.get("contest", "")).strip()
                    number = imports.checked_number(raw_number) if raw_number else None
                    last_caixa_query = current
                    raw, source = await run_in_threadpool(imports.fetch_caixa, number)
                    ident, _ = await run_in_threadpool(imports.prepare, store, raw, "json", source)
                    return RedirectResponse(f"/importacoes/{ident}", status_code=303)
                case "logout":
                    request.session.clear()
                    return RedirectResponse("/login", status_code=303)
                case "budget":
                    month = str(form.get("month", ""))
                    store.set_budget(month, money(str(form.get("amount", ""))))
                    target = "/?month=" + month
                    message = "Limite mensal salvo."
                case "create":
                    ident = store.create_bet(
                        int(form.get("contest", 0)),
                        str(form.get("numbers", "")),
                        str(form.get("note", "")),
                    )
                    target = f"/apostas/{ident}"
                    message = "Jogo salvo como rascunho. Nenhum gasto registrado."
                case "confirm" | "cancel" | "receive" | "receipt":
                    ident = int(form.get("id", 0))
                    store.get(ident)
                    target = f"/apostas/{ident}"
                    if action == "confirm":
                        store.confirm(
                            ident,
                            money(str(form.get("cost", "")), positive=True),
                            str(form.get("paid_on", "")),
                            form.get("duplicate") == "yes",
                        )
                        message = "Aposta confirmada e gasto registrado."
                    elif action == "cancel":
                        store.cancel(ident, str(form.get("reason", "")))
                        message = "Registro cancelado. A alteração ficou na auditoria."
                    elif action == "receive":
                        store.receive(ident, str(form.get("received_on", "")))
                        message = "Recebimento registrado."
                    else:
                        upload = form.get("receipt")
                        if not hasattr(upload, "read"):
                            raise ValueError("Escolha um comprovante PDF, JPEG ou PNG.")
                        data = await upload.read(MAX_UPLOAD + 1)
                        await upload.close()
                        if len(data) > MAX_UPLOAD:
                            raise ValueError("O comprovante deve ter até 5 MiB.")
                        if data.startswith(b"%PDF-"):
                            ext, media = "pdf", "application/pdf"
                        elif data.startswith(b"\x89PNG\r\n\x1a\n"):
                            ext, media = "png", "image/png"
                        elif data.startswith(b"\xff\xd8\xff"):
                            ext, media = "jpg", "image/jpeg"
                        else:
                            raise ValueError("Formato não reconhecido. Use PDF, JPEG ou PNG.")
                        filename = f"{secrets.token_hex(24)}.{ext}"
                        path = uploads / filename
                        with path.open("xb") as handle:
                            os.chmod(path, 0o600)
                            handle.write(data)
                        try:
                            store.receipt(ident, filename, media, upload.filename or "comprovante")
                        except BaseException:
                            path.unlink(missing_ok=True)
                            raise
                        message = "Comprovante salvo com acesso privado."
                case "result":
                    target = "/resultados"
                    prizes = []
                    for hit in range(11, 16):
                        raw = str(form.get(f"p{hit}", "")).strip()
                        prizes.append(money(raw) if raw else None)
                    store.save_contest(
                        int(form.get("contest", 0)),
                        str(form.get("draw_date", "")),
                        str(form.get("numbers", "")),
                        prizes,
                        str(form.get("source", "")),
                        str(form.get("reason", "")),
                    )
                    message = "Resultado salvo. Apostas confirmadas foram conferidas."
                case _:
                    raise HTTPException(404)
        except ValueError as error:
            return redirect(request, str(error), error=True, target=target)
        return redirect(request, message, target=target)

    @app.get("/apostas/{ident}/comprovante")
    async def receipt(ident: int):
        try:
            bet = store.get(ident)
        except ValueError:
            raise HTTPException(404) from None
        if not bet["receipt"]:
            raise HTTPException(404)
        path = uploads / bet["receipt"]
        if not path.is_file():
            raise HTTPException(404)
        return FileResponse(
            path, media_type=bet["receipt_type"], filename="comprovante." + path.suffix[1:]
        )

    @app.get("/exportar.csv")
    async def export(request: Request):
        month = request.query_params.get("month")
        if month:
            try:
                month_key(month)
            except ValueError:
                raise HTTPException(400) from None
        output = io.StringIO(newline="")
        fields = [
            "id",
            "contest",
            "numbers",
            "status",
            "paid_on",
            "cost",
            "hits",
            "prize",
            "received",
            "received_on",
        ]
        writer = csv.writer(output, delimiter=";")
        writer.writerow(
            [
                "id",
                "concurso",
                "dezenas",
                "status",
                "compra",
                "custo_centavos",
                "acertos",
                "premio_centavos",
                "recebido_centavos",
                "recebimento",
            ]
        )
        for bet in store.list_bets(month):
            writer.writerow([bet[field] for field in fields])
        return Response(
            "\ufeff" + output.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="minhas-apostas.csv"'},
        )

    return app
