import json

import pytest
from fake_tr import FakeApi, factory
from test_tr_fetch import PORTFOLIO_RESPONSES, _item, _pages

from finanzas import cli, config, db, service
from finanzas import sync as sync_alias
from finanzas.config import SHARED_DIR
from finanzas.tr import credentials
from finanzas.tr.session import TRSession


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "datos"
    monkeypatch.setattr(config, "DATA_DIR", d)
    monkeypatch.setattr(config, "DB_PATH", d / "finanzas.db")
    monkeypatch.setattr(config, "EVENTS_FILE", d / "raw" / "all_events.json")
    monkeypatch.setattr(config, "COOKIES_FILE", d / "tr_cookies.txt")
    monkeypatch.setattr(config, "LOCK_FILE", d / "sync.lock")
    return d


def _use_api(monkeypatch, tmp_path, api):
    def make(creds=None):
        return TRSession(creds, cookies_file=config.COOKIES_FILE, api_factory=factory(api),
                         pytr_dir=tmp_path / "pytr", sleep=lambda s: None)

    monkeypatch.setattr(cli, "_session", make)
    monkeypatch.setattr(service, "TRSession", make)


def test_desktop_commands_dispatch(monkeypatch):
    from finanzas.agent import app as agent_app
    from finanzas.agent import dashboard

    calls = []
    monkeypatch.setattr(agent_app, "main", lambda argv=None: calls.append(("agent", argv)) or 0)
    monkeypatch.setattr(dashboard, "main", lambda argv=None: calls.append(("dashboard", argv)) or 0)
    assert cli.main(["agent"]) == 0
    assert cli.main(["agent", "--background"]) == 0
    assert cli.main(["dashboard"]) == 0
    assert calls == [("agent", []), ("agent", ["--background"]), ("dashboard", None)]


def test_piped_output_is_utf8():
    import io

    raw = io.BytesIO()
    piped = io.TextIOWrapper(raw, encoding="cp1252")
    cli.configure_streams([piped, None])
    print("Teléfono −1,00 €", file=piped, end="")
    piped.flush()
    assert raw.getvalue().decode("utf-8") == "Teléfono −1,00 €"


def test_import_offline(data_dir, tmp_path, capsys):
    events = [c["event"] for c in json.loads((SHARED_DIR / "fixtures" / "events.json").read_text("utf-8"))["cases"]]
    path = tmp_path / "all_events.json"
    path.write_text(json.dumps(events), encoding="utf-8")
    assert cli.main(["import", str(path)]) == 0
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] > 0
    assert "nuevos" in capsys.readouterr().out
    assert cli.main(["import", str(tmp_path / "no-existe.json")]) == 1


def test_login_asks_credentials_once_and_waits_for_the_app(data_dir, tmp_path, monkeypatch, capsys):
    api = FakeApi(statuses=("PENDING", "CONFIRMED"))
    _use_api(monkeypatch, tmp_path, api)
    monkeypatch.setattr("builtins.input", lambda prompt="": "+34600000000")
    monkeypatch.setattr(cli, "getpass", lambda prompt="": "1234")

    assert cli.main(["login"]) == 0
    out = capsys.readouterr().out
    assert "Confirma el acceso en la app de Trade Republic" in out
    assert credentials.load() == credentials.Credentials("+34600000000", "1234")

    # La segunda vez usa las credenciales guardadas (no pregunta) y la sesión ya vale.
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("no debería preguntar"))
    _use_api(monkeypatch, tmp_path, FakeApi(valid_session=True))
    assert cli.main(["login"]) == 0
    assert "Ya tienes la sesión iniciada" in capsys.readouterr().out


def test_login_change_starts_a_new_login_and_saves_only_on_success(data_dir, tmp_path, monkeypatch, capsys):
    credentials.save("+34600000000", "1234")
    answers = iter(["+34611111111"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr(cli, "getpass", lambda prompt="": "9999")
    # La sesión guardada (de la cuenta anterior) seguiría valiendo: no se reutiliza.
    api = FakeApi(valid_session=True, statuses=("PENDING", "REJECTED"))
    _use_api(monkeypatch, tmp_path, api)
    assert cli.main(["login", "--cambiar"]) == cli.EXIT_LOGIN_REQUIRED
    assert "resume" not in api.calls and "initiate" in api.calls
    assert credentials.load() == credentials.Credentials("+34600000000", "1234")  # rechazadas: no se guardan

    answers = iter(["+34611111111"])
    _use_api(monkeypatch, tmp_path, FakeApi(valid_session=True, statuses=("PENDING", "CONFIRMED")))
    assert cli.main(["login", "--cambiar"]) == 0
    assert credentials.load() == credentials.Credentials("+34611111111", "9999")


def test_login_with_authenticator_code(data_dir, tmp_path, monkeypatch, capsys):
    credentials.save("+34600000000", "1234")
    api = FakeApi(needs_code=True)
    _use_api(monkeypatch, tmp_path, api)
    monkeypatch.setattr("builtins.input", lambda prompt="": "123456")
    assert cli.main(["login"]) == 0
    assert ("complete", "123456") in api.calls


def test_login_rejected(data_dir, tmp_path, monkeypatch, capsys):
    credentials.save("+34600000000", "1234")
    _use_api(monkeypatch, tmp_path, FakeApi(statuses=("PENDING", "REJECTED")))
    assert cli.main(["login"]) == cli.EXIT_LOGIN_REQUIRED
    out = capsys.readouterr().out
    assert "rechazado" in out and "--cambiar" not in out


def test_login_expired_does_not_blame_the_pin(data_dir, tmp_path, monkeypatch, capsys):
    credentials.save("+34600000000", "1234")
    _use_api(monkeypatch, tmp_path, FakeApi(statuses=("PENDING", "GONE")))
    assert cli.main(["login"]) == cli.EXIT_LOGIN_REQUIRED
    out = capsys.readouterr().out
    assert "No has confirmado el acceso a tiempo; vuelve a intentarlo." in out and "--cambiar" not in out


def test_login_wrong_pin_shows_the_hint(data_dir, tmp_path, monkeypatch, capsys):
    import requests

    class WrongPin(FakeApi):
        def initiate_weblogin(self):
            response = requests.Response()
            response.status_code = 401
            raise requests.HTTPError("401 Client Error", response=response)

    credentials.save("+34600000000", "1234")
    _use_api(monkeypatch, tmp_path, WrongPin())
    assert cli.main(["login"]) == cli.EXIT_LOGIN_REQUIRED
    out = capsys.readouterr().out
    assert "no acepta el teléfono o el PIN" in out and "--cambiar" in out


def test_sync_and_status(data_dir, tmp_path, monkeypatch, capsys):
    credentials.save("+34600000000", "1234")
    _use_api(monkeypatch, tmp_path, FakeApi(valid_session=True, responses=PORTFOLIO_RESPONSES,
                                            timeline_pages=_pages([_item(2), _item(1)])))
    assert cli.main(["sync"]) == 0
    assert "2 movimientos nuevos" in capsys.readouterr().out

    _use_api(monkeypatch, tmp_path, FakeApi(valid_session=False))
    assert cli.main(["sync", "--full"]) == cli.EXIT_LOGIN_REQUIRED
    assert "finanzas login" in capsys.readouterr().out

    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "2 movimientos" in out and "login_required" in out and "Última correcta" in out


def test_logout(data_dir, tmp_path, monkeypatch, capsys):
    credentials.save("+34600000000", "1234")
    _use_api(monkeypatch, tmp_path, FakeApi())
    config.COOKIES_FILE.parent.mkdir(parents=True)
    config.COOKIES_FILE.write_text("# Netscape HTTP Cookie File\n")
    assert cli.main(["logout", "--mantener-credenciales"]) == 0
    assert not config.COOKIES_FILE.exists() and credentials.load() is not None
    assert cli.main(["logout"]) == 0
    assert credentials.load() is None


def test_python_m_finanzas_sync_alias(data_dir, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "main", lambda argv: calls.append(argv) or 0)
    sync_alias.main([])
    sync_alias.main(["--full"])
    sync_alias.main(["--demo"])
    sync_alias.main(["--solo-importar"])
    assert calls == [["sync"], ["sync", "--full"], ["demo"], ["import", str(config.EVENTS_FILE)]]
