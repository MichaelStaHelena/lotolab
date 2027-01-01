import stat
import sys
from pathlib import Path

import pytest

from lotolab.__main__ import main
from lotolab.security import verify_password


def test_local_setup_creates_private_config_and_never_overwrites(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["lotolab", "setup-local"])
    monkeypatch.setattr("getpass.getpass", lambda prompt: "uma senha longa local")
    main()
    path = Path(".env")
    content = path.read_text()
    assert "uma senha longa local" not in content
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    line = next(line for line in content.splitlines() if line.startswith("LOTOLAB_PASSWORD_HASH="))
    encoded = line.split("=", 1)[1].strip("'")
    assert verify_password("uma senha longa local", encoded)
    with pytest.raises(SystemExit):
        main()
    assert path.read_text() == content


def test_cli_import_defaults_to_preview_and_can_apply(monkeypatch, tmp_path, capsys):
    import json

    from lotolab.store import Store

    source = tmp_path / "history.txt"
    source.write_text(
        "Concurso: 1 | Data: 29/09/2003 | Números: " + " ".join(map(str, range(1, 16)))
    )
    monkeypatch.setenv("LOTOLAB_DATA_DIR", str(tmp_path / "data"))
    args = ["lotolab", "import-results", str(source), "--source", "Histórico fornecido"]
    monkeypatch.setattr(sys, "argv", args)
    main()
    preview = json.loads(capsys.readouterr().out)
    assert preview["applied"] is False
    assert Store(tmp_path / "data").contests() == []
    monkeypatch.setattr(sys, "argv", [*args, "--apply"])
    main()
    assert json.loads(capsys.readouterr().out)["applied"] is True
    assert len(Store(tmp_path / "data").contests()) == 1
