"""Comandos de operação; não executam apostas."""

import argparse
import getpass
import json
import os
import secrets
import shutil
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from . import imports
from .security import password_hash
from .store import Store


def backup(data_dir, destination):
    store = Store(data_dir)
    root = Path(destination)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = root / (datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(3))
    target.mkdir(mode=0o700)
    try:
        # Impede mudanças de vínculos dos comprovantes durante a cópia.
        with store.write(), store.read() as source:
            with closing(sqlite3.connect(target / "lotolab.sqlite3")) as dest:
                source.backup(dest)
                if dest.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise RuntimeError("Backup com falha de integridade.")
            (target / "lotolab.sqlite3").chmod(0o600)
            if (store.directory / "receipts").exists():
                shutil.copytree(store.directory / "receipts", target / "receipts")
    except BaseException:
        shutil.rmtree(target)
        raise
    return target


def restore(source_dir, destination):
    source = Path(source_dir)
    destination = Path(destination)
    if destination.exists():
        raise ValueError("O destino deve ser uma pasta nova. A restauração não sobrescreve dados.")
    database = source / "lotolab.sqlite3"
    if not database.is_file():
        raise ValueError("Banco não encontrado no backup.")
    with closing(sqlite3.connect(f"file:{database.resolve()}?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Backup com falha de integridade.")
        refs = [r[0] for r in db.execute("SELECT receipt FROM bets WHERE receipt IS NOT NULL")]
    for name in refs:
        if Path(name).name != name or not (source / "receipts" / name).is_file():
            raise ValueError("Backup incompleto: comprovante ausente ou inválido.")
    shutil.copytree(source, destination)
    destination.chmod(0o700)
    database = destination / "lotolab.sqlite3"
    database.chmod(0o600)
    return destination


def main():
    parser = argparse.ArgumentParser(description="Operação do LotoLab")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("password", help="Gerar hash de senha sem gravar a senha")
    sub.add_parser("setup-local", help="Criar .env privado para acesso local HTTP")
    b = sub.add_parser("backup")
    b.add_argument("--destination", default="./backups")
    r = sub.add_parser("restore")
    r.add_argument("source")
    r.add_argument("destination")
    importer = sub.add_parser(
        "import-results", help="Validar e importar histórico TXT ou JSON Caixa"
    )
    importer.add_argument("file")
    importer.add_argument("--format", choices=("txt", "json"), default="txt")
    importer.add_argument("--source", required=True)
    importer.add_argument(
        "--apply", action="store_true", help="Confirmar importação; sem esta opção só cria prévia"
    )
    fetch = sub.add_parser("fetch-caixa", help="Consultar concurso na Caixa e preparar importação")
    fetch.add_argument("--contest", type=int)
    fetch.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.command in ("password", "setup-local"):
        if args.command == "setup-local" and Path(".env").exists():
            parser.error(".env já existe; não será sobrescrito.")
        first = getpass.getpass("Nova senha (mínimo 12 caracteres): ")
        if first != getpass.getpass("Repita a senha: "):
            parser.error("As senhas não coincidem.")
        try:
            encoded = password_hash(first)
            if args.command == "password":
                print(encoded)
            else:
                content = (
                    f"LOTOLAB_SECRET='{secrets.token_hex(32)}'\n"
                    f"LOTOLAB_PASSWORD_HASH='{encoded}'\n"
                    "LOTOLAB_DATA_DIR='./data'\n"
                    "LOTOLAB_INSECURE_COOKIE=true\n"
                    "LOTOLAB_HOSTS='localhost,127.0.0.1,[::1]'\n"
                )
                fd = os.open(".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w") as handle:
                    handle.write(content)
                print("Configuração local criada. Use a senha escolhida para entrar.")
        except ValueError as error:
            parser.error(str(error))
    elif args.command == "backup":
        print(backup(os.getenv("LOTOLAB_DATA_DIR", "./data"), args.destination))
    elif args.command in ("import-results", "fetch-caixa"):
        try:
            if args.command == "import-results":
                with Path(args.file).open("rb") as handle:
                    raw = handle.read(imports.MAX_IMPORT + 1)
                format, source = args.format, args.source
            else:
                raw, source = imports.fetch_caixa(args.contest)
                format = "json"
            store = Store(os.getenv("LOTOLAB_DATA_DIR", "./data"))
            ident, report = imports.prepare(store, raw, format, source)
            if args.apply:
                report = imports.commit(store, ident)
            print(
                json.dumps(
                    {"id": ident, "applied": args.apply, "report": report}, ensure_ascii=False
                )
            )
        except (ValueError, OSError) as error:
            parser.error(str(error))
    else:
        try:
            print(restore(args.source, args.destination))
        except ValueError as error:
            parser.error(str(error))


if __name__ == "__main__":
    main()
