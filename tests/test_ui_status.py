from datetime import datetime

from finanzas import db, service
from finanzas.service import SyncResult
from finanzas.ui import onboarding, status

NOW = datetime(2026, 11, 30, 12, 0)


def _row(status_, finished="2026-11-30T11:48:00", message=None):
    return {"status": status_, "finished_at": finished, "message": message}


def test_ago():
    assert status.ago("2026-11-30T11:59:30", NOW) == "hace un momento"
    assert status.ago("2026-11-30T11:48:00", NOW) == "hace 12 min"
    assert status.ago("2026-11-30T09:00:00", NOW) == "hace 3 h"
    assert status.ago("2026-11-29T18:04:00", NOW) == "ayer a las 18:04"
    assert status.ago("2026-11-03T09:15:00", NOW) == "el 3 nov a las 9:15"
    assert status.ago(None, NOW) == "nunca"


def test_describe_states():
    ok = _row("ok")
    assert status.describe({"last": ok, "last_ok": ok}, {}, NOW)["text"] == "Actualizado hace 12 min"
    assert status.describe({"last": None, "last_ok": None}, {}, NOW)["text"] == "Aún no se ha sincronizado"

    login = status.describe({"last": _row("login_required"), "last_ok": ok}, {}, NOW)
    assert login["action"] == "login" and login["tone"] == "neg" and login["sub"] == "Actualizado hace 12 min"

    err = status.describe({"last": _row("error", message="sin red"), "last_ok": None}, {}, NOW)
    assert err["text"] == "No se pudo sincronizar" and err["detail"] == "sin red"

    busy = status.describe({"last": ok, "last_ok": ok, "running": False},
                           {"running": True, "message": "Descargando cartera…"}, NOW)
    assert busy["busy"] and busy["text"] == "Descargando cartera…"
    other = status.describe({"last": ok, "last_ok": ok, "running": True}, {"running": False}, NOW)
    assert other["busy"] and other["text"] == "Sincronizando…"


def test_result_text():
    assert status.result_text(SyncResult(service.OK, new=1)) == "Sincronizado · 1 movimiento nuevo"
    assert status.result_text(SyncResult(service.OK, new=3, updated=2)) == \
        "Sincronizado · 3 movimientos nuevos, 2 actualizados"
    assert status.result_text(SyncResult(service.OK)) == "Sincronizado · no hay movimientos nuevos"
    assert "confirmes" in status.result_text(SyncResult(service.LOGIN_REQUIRED))
    assert status.result_text(SyncResult(service.ERROR, message="x")) == "No se pudo sincronizar: x"


def test_sync_info_reads_the_log(tmp_path):
    path = tmp_path / "finanzas.db"
    assert status.sync_info(path)["last"] is None
    with db.connect(path) as conn:
        db.log_sync(conn, "2026-11-30T10:00:00", "2026-11-30T10:01:00", "ok", 3)
        db.log_sync(conn, "2026-11-30T11:00:00", "2026-11-30T11:00:05", "login_required")
    info = status.sync_info(path)
    assert info["last"]["status"] == "login_required" and info["last_ok"]["new"] == 3


def test_phone_normalization_and_validation():
    assert onboarding.normalize_phone("600 12 34 56") == "+34600123456"
    assert onboarding.normalize_phone("0049 151 2345678") == "+491512345678"
    assert onboarding.normalize_phone("+34-600-123-456") == "+34600123456"
    assert onboarding.validate("+34600123456", "1234") is None
    assert "prefijo" in onboarding.validate("+34", "1234")
    assert "4 cifras" in onboarding.validate("+34600123456", "12a4")
