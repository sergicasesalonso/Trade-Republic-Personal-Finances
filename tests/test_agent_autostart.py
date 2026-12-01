import os
from pathlib import Path

import pytest

from finanzas import config, prefs
from finanzas.agent import autostart


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "finanzas.db")


def test_enable_and_disable_with_a_fake_creator(tmp_path):
    made = []

    def creator(path: Path, sc):
        made.append((path, sc))
        path.write_text("lnk")

    folder = tmp_path / "Startup"
    assert not autostart.is_enabled(folder)
    assert autostart.set_enabled(True, folder, creator)
    assert autostart.is_enabled(folder) and prefs.get(prefs.AUTOSTART) is True
    path, sc = made[0]
    assert path == folder / "Finanzas.lnk"
    assert sc.arguments == "-m finanzas agent --background"
    assert sc.icon.name == "app.ico" and sc.workdir == config.ROOT
    assert autostart.set_enabled(False, folder, creator)
    assert not autostart.is_enabled(folder) and prefs.get(prefs.AUTOSTART) is False


def test_noop_without_a_startup_folder(monkeypatch):
    monkeypatch.setattr(autostart, "startup_dir", lambda: None)
    assert autostart.enable(creator=lambda p, s: pytest.fail("no debe crear nada")) is False
    assert autostart.disable() is False and autostart.is_enabled() is False


def test_startup_dir_only_on_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(autostart, "IS_WINDOWS", False)
    assert autostart.startup_dir() is None
    monkeypatch.setattr(autostart, "IS_WINDOWS", True)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert autostart.startup_dir() == tmp_path / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def test_gui_python_prefers_pythonw(tmp_path):
    exe = tmp_path / "python.exe"
    exe.write_text("")
    assert autostart.gui_python(str(exe)) == exe
    (tmp_path / "pythonw.exe").write_text("")
    assert autostart.gui_python(str(exe)) == tmp_path / "pythonw.exe"


def test_powershell_quoting():
    assert autostart._ps_quote("C:/it's") == "'C:/it''s'"


@pytest.mark.skipif(os.name != "nt", reason="crea un .lnk de verdad con WScript.Shell")
def test_real_shortcut_in_a_temp_folder(tmp_path):
    folder = tmp_path / "Startup con espacios"
    assert autostart.enable(folder)
    assert (folder / "Finanzas.lnk").stat().st_size > 0
