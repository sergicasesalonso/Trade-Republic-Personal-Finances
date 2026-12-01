import json

import pytest
from fake_tr import FakeApi, factory
from test_tr_fetch import PORTFOLIO_RESPONSES, _item, _pages

from finanzas import db, service
from finanzas.lock import SyncLock
from finanzas.tr import credentials
from finanzas.tr.session import TRSession

CREDS = credentials.Credentials("+34600000000", "1234")


@pytest.fixture
def paths(tmp_path):
    return {"db_path": tmp_path / "finanzas.db", "lock_path": tmp_path / "sync.lock",
            "events_file": tmp_path / "raw" / "all_events.json"}


def _session(tmp_path, api, creds=CREDS):
    return TRSession(creds, cookies_file=tmp_path / "tr_cookies.txt", api_factory=factory(api),
                     pytr_dir=tmp_path / "pytr", sleep=lambda s: None)


def _api(**kw):
    kw.setdefault("timeline_pages", _pages([_item(3), _item(2)], [_item(1)]))
    kw.setdefault("responses", PORTFOLIO_RESPONSES)
    return FakeApi(**kw)


def _log(path):
    with db.connect(path) as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM sync_log ORDER BY id")]


def test_sync_downloads_saves_and_logs(tmp_path, paths):
    api = _api(valid_session=True)
    statuses = []
    r = service.run_sync(session=_session(tmp_path, api), on_status=statuses.append, **paths)

    assert r.status == "ok" and (r.new, r.updated) == (3, 0)
    assert r.positions == 4 and r.cash == 1234.56
    with db.connect(paths["db_path"]) as conn:
        assert len(db.transactions_df(conn)) == 3
        assert len(db.positions_df(conn)) == 4
        assert len(db.snapshots_df(conn)) == 1
    log = _log(paths["db_path"])
    assert [x["status"] for x in log] == ["ok"] and log[0]["new"] == 3 and log[0]["finished_at"]
    archived = json.loads(paths["events_file"].read_text(encoding="utf-8"))
    assert {e["id"] for e in archived} == {"e1", "e2", "e3"}
    assert any("Descargando movimientos" in s for s in statuses)
    assert api.closed == 1 and not SyncLock(paths["lock_path"]).is_locked()


DAYS = {4: "2024-06-30", 3: "2024-06-29", 2: "2024-06-10", 1: "2024-06-01", 0: "2024-05-01"}


def _timeline_calls(api):
    return [c for c in api.calls if isinstance(c, tuple) and c[1]["type"] == "timelineTransactions"]


def test_second_sync_is_incremental_and_keeps_one_snapshot_per_day(tmp_path, paths):
    first = _pages([_item(3, day=DAYS[3]), _item(2, day=DAYS[2])], [_item(1, day=DAYS[1])])
    service.run_sync(session=_session(tmp_path, _api(valid_session=True, timeline_pages=first)), **paths)
    pages = _pages([_item(4, day=DAYS[4]), _item(3, day=DAYS[3])], [_item(2, day=DAYS[2]), _item(1, day=DAYS[1])],
                   [_item(0, day=DAYS[0])])
    api = _api(valid_session=True, timeline_pages=pages)
    r = service.run_sync(session=_session(tmp_path, api), **paths)

    assert (r.status, r.new, r.updated) == ("ok", 1, 0)
    # La segunda página ya es toda conocida y llega a antes de los 14 días: no pide la tercera.
    assert len(_timeline_calls(api)) == 2
    with db.connect(paths["db_path"]) as conn:
        assert len(db.snapshots_df(conn)) == 1


def test_incremental_sync_updates_settled_amounts_and_removes_cancelled(tmp_path, paths):
    first = _pages([_item(3, day=DAYS[3], amount=-10.0, status="PENDING"), _item(2, day=DAYS[2])],
                   [_item(1, day=DAYS[1], amount=-7.0, status="PENDING")])
    service.run_sync(session=_session(tmp_path, _api(valid_session=True, timeline_pages=first)), **paths)
    with db.connect(paths["db_path"]) as conn:
        db.set_category(conn, "e3", "Ocio")
    # Días después: e3 se liquida por otro importe y e1 se anula.
    later = _pages([_item(4, day=DAYS[4]), _item(3, day=DAYS[3], amount=-12.5)],
                   [_item(2, day=DAYS[2]), _item(1, day=DAYS[1], amount=-7.0, status="CANCELED")],
                   [_item(0, day=DAYS[0])])
    api = _api(valid_session=True, timeline_pages=later)
    r = service.run_sync(session=_session(tmp_path, api), **paths)

    assert (r.status, r.new, r.updated, r.removed) == ("ok", 1, 1, 1)
    assert "1 anulados" in r.message
    with db.connect(paths["db_path"]) as conn:
        rows = {x["id"]: dict(x) for x in conn.execute("SELECT * FROM transactions")}
    assert set(rows) == {"e4", "e3", "e2"}
    assert rows["e3"]["amount"] == -12.5 and rows["e3"]["category"] == "Ocio" and rows["e3"]["category_manual"]


def test_full_sync_removes_cancelled(tmp_path, paths):
    service.run_sync(session=_session(tmp_path, _api(valid_session=True)), **paths)
    pages = _pages([_item(3), _item(2, status="FAILED")], [_item(1)])
    r = service.run_sync(full=True, session=_session(tmp_path, _api(valid_session=True, timeline_pages=pages)),
                         **paths)
    assert r.removed == 1
    with db.connect(paths["db_path"]) as conn:
        assert db.known_ids(conn) == {"e3", "e1"}


def test_first_successful_sync_reads_everything(tmp_path, paths):
    with db.connect(paths["db_path"]) as conn:  # base importada antes, sin sincronizaciones
        db.upsert_transactions(conn, [{"id": f"e{i}", "timestamp": "2024-06-01T12:00:00", "date": "2024-06-01",
                                       "title": "x", "subtitle": "", "event_type": "CARD_TRANSACTION",
                                       "amount": -1.0, "currency": "EUR"} for i in (1, 2, 3)])
    api = _api(valid_session=True)
    r = service.run_sync(session=_session(tmp_path, api), **paths)
    assert r.updated == 3  # títulos e iconos completados
    assert len([c for c in api.calls if isinstance(c, tuple) and c[1]["type"] == "timelineTransactions"]) == 2


def test_full_sync_reads_all_pages(tmp_path, paths):
    service.run_sync(session=_session(tmp_path, _api(valid_session=True)), **paths)
    api = _api(valid_session=True)
    service.run_sync(full=True, session=_session(tmp_path, api), **paths)
    assert len([c for c in api.calls if isinstance(c, tuple) and c[1]["type"] == "timelineTransactions"]) == 2


def test_expired_session_reports_login_required_without_starting_a_login(tmp_path, paths):
    api = _api(valid_session=False)
    seen = []
    r = service.run_sync(session=_session(tmp_path, api), on_login_required=seen.append, **paths)

    assert r.status == "login_required" and seen == [None]
    assert "initiate" not in api.calls
    assert [x["status"] for x in _log(paths["db_path"])] == ["login_required"]


def test_missing_credentials_is_login_required(tmp_path, paths):
    r = service.run_sync(session=_session(tmp_path, _api(), creds=None), interactive=True, **paths)
    assert r.status == "login_required" and "finanzas login" in r.message


def test_interactive_login_with_app_confirmation(tmp_path, paths):
    api = _api(valid_session=False, statuses=("PENDING", "CONFIRMED"))
    challenges = []
    r = service.run_sync(session=_session(tmp_path, api), interactive=True,
                         on_login_required=challenges.append, **paths)
    assert r.status == "ok" and "initiate" in api.calls
    assert len(challenges) == 1 and not challenges[0].needs_code


def test_interactive_login_with_authenticator_code(tmp_path, paths):
    api = _api(valid_session=False, needs_code=True)
    r = service.run_sync(session=_session(tmp_path, api), interactive=True,
                         on_login_required=lambda challenge: "123456", **paths)
    assert r.status == "ok" and ("complete", "123456") in api.calls

    api = _api(valid_session=False, needs_code=True)
    r = service.run_sync(session=_session(tmp_path, api), interactive=True,
                         on_login_required=lambda challenge: "000000", **paths)
    assert r.status == "login_required"


def test_lock_contention_returns_busy_and_does_not_log(tmp_path, paths):
    holder = SyncLock(paths["lock_path"])
    assert holder.acquire()
    try:
        api = _api(valid_session=True)
        r = service.run_sync(session=_session(tmp_path, api), **paths)
        assert r.status == "busy" and api.calls == []
        assert service.sync_status(paths["db_path"], paths["lock_path"])["running"] is True
    finally:
        holder.release()
    assert not paths["db_path"].exists() or _log(paths["db_path"]) == []


def test_fetch_error_is_logged_as_error(tmp_path, paths):
    api = _api(valid_session=True, timeline_pages=[{"items": [_item(1)], "cursors": {"after": "c1"}}])
    r = service.run_sync(full=True, session=_session(tmp_path, api), **paths)
    assert r.status == "error" and r.message
    assert [x["status"] for x in _log(paths["db_path"])] == ["error"]
    assert not SyncLock(paths["lock_path"]).is_locked()


def test_portfolio_failure_still_saves_transactions(tmp_path, paths):
    api = _api(valid_session=True, responses={})
    r = service.run_sync(session=_session(tmp_path, api), **paths)
    assert r.status == "ok" and r.new == 3 and r.positions is None
    assert "cartera" in r.message


def test_last_sync_and_status(tmp_path, paths):
    assert service.last_sync(paths["db_path"]) is None
    service.run_sync(session=_session(tmp_path, _api(valid_session=False)), **paths)
    service.run_sync(session=_session(tmp_path, _api(valid_session=True)), **paths)
    service.run_sync(session=_session(tmp_path, _api(valid_session=False)), **paths)

    assert service.last_sync(paths["db_path"])["status"] == "login_required"
    assert service.last_sync(paths["db_path"], "ok")["new"] == 3
    status = service.sync_status(paths["db_path"], paths["lock_path"], tmp_path / "tr_cookies.txt")
    assert status["running"] is False and status["last_ok"]["status"] == "ok"
    assert status["has_credentials"] is False  # el keyring de los tests está vacío
