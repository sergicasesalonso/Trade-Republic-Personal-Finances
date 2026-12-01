import threading

from fake_tr import FakeApi, factory

from finanzas import jobs
from finanzas.service import OK, SyncResult
from finanzas.tr import credentials
from finanzas.tr.session import TRSession


def _factory(tmp_path, api):
    def make(creds):
        return TRSession(creds, cookies_file=tmp_path / "tr_cookies.txt", api_factory=factory(api),
                         pytr_dir=tmp_path / "pytr", sleep=lambda s: None)
    return make


def _fake_sync(calls):
    def sync(full=False, session=None, on_status=None):
        calls.append({"full": full, "session": session})
        if on_status:
            on_status("Descargando movimientos…")
        return SyncResult(OK, new=5, message="Sincronizado: 5 movimientos nuevos.")
    return sync


def test_sync_job_runs_in_background_and_counts_runs():
    gate = threading.Event()
    seen = []

    def runner(full=False, on_status=None):
        on_status("Descargando…")
        gate.wait(5)
        seen.append(full)
        return SyncResult(OK, new=2)

    job = jobs.SyncJob(runner)
    assert job.start(full=True)
    assert not job.start()  # ya hay una en marcha
    snap = job.snapshot()
    assert snap["running"] and snap["seq"] == 0
    gate.set()
    assert job.wait(5)
    snap = job.snapshot()
    assert not snap["running"] and snap["seq"] == 1 and snap["result"].new == 2 and seen == [True]


def test_sync_job_survives_a_crashing_runner():
    def runner(full=False, on_status=None):
        raise RuntimeError("boom")

    job = jobs.SyncJob(runner)
    job.start()
    job.wait(5)
    assert job.snapshot()["result"].status == "error" and "boom" in job.snapshot()["result"].message


def test_login_flow_with_phone_confirmation_saves_credentials_and_syncs(tmp_path):
    api = FakeApi(statuses=("PENDING", "PENDING", "CONFIRMED"))
    calls, states = [], []
    flow = jobs.LoginFlow("+34600000000", "1234", session_factory=_factory(tmp_path, api),
                          sync=_fake_sync(calls), on_change=lambda s: states.append(s.state))
    flow.start()
    final = flow.wait(5)
    assert final.state == jobs.DONE and final.result.new == 5
    assert calls[0]["full"] is True
    assert credentials.load() == credentials.Credentials("+34600000000", "1234")
    assert "initiate" in api.calls
    assert jobs.WAITING in states and states[-1] == jobs.DONE


def test_login_flow_reuses_a_valid_session_without_a_push(tmp_path):
    credentials.save("+34600000000", "1234")
    api = FakeApi(valid_session=True)
    calls = []
    flow = jobs.LoginFlow(session_factory=_factory(tmp_path, api), sync=_fake_sync(calls)).start()
    assert flow.wait(5).state == jobs.DONE
    assert "initiate" not in api.calls


def test_login_flow_with_authenticator_code_allows_a_retry(tmp_path):
    api = FakeApi(needs_code=True)
    calls = []
    states = []
    need_code = threading.Event()

    def on_change(s):
        states.append(s)
        if s.state == jobs.NEED_CODE:
            need_code.set()

    flow = jobs.LoginFlow("+34600000000", "1234", session_factory=_factory(tmp_path, api),
                          sync=_fake_sync(calls), on_change=on_change).start()
    assert need_code.wait(5)
    need_code.clear()
    flow.submit_code("000000")
    assert need_code.wait(5)
    assert flow.snapshot().error.startswith("El código no es correcto")
    flow.submit_code("123456")
    assert flow.wait(5).state == jobs.DONE
    assert ("complete", "123456") in api.calls and len(calls) == 1


def test_login_flow_rejected_and_cancelled(tmp_path):
    api = FakeApi(statuses=("PENDING", "REJECTED"))
    flow = jobs.LoginFlow("+34600000000", "1234", session_factory=_factory(tmp_path, api),
                          sync=_fake_sync([])).start()
    final = flow.wait(5)
    assert final.state == jobs.FAILED and "REJECTED" in final.error

    api = FakeApi(statuses=("PENDING",))
    flow = jobs.LoginFlow("+34600000000", "1234", session_factory=_factory(tmp_path, api),
                          sync=_fake_sync([]))
    flow.cancel()
    flow.start()
    assert flow.wait(5).state == jobs.CANCELLED


def test_login_flow_needs_both_phone_and_pin(tmp_path):
    flow = jobs.LoginFlow("+34600000000", "", session_factory=_factory(tmp_path, FakeApi()),
                          sync=_fake_sync([])).start()
    final = flow.wait(5)
    assert final.state == jobs.FAILED and "PIN" in final.error


def test_login_flow_times_out(tmp_path):
    clock = {"t": 1000.0}
    api = FakeApi(needs_code=True)
    flow = jobs.LoginFlow("+34600000000", "1234", session_factory=_factory(tmp_path, api),
                          sync=_fake_sync([]), timeout=10, clock=lambda: clock["t"]).start()
    for _ in range(200):
        if flow.snapshot().state == jobs.NEED_CODE:
            break
        threading.Event().wait(0.01)
    assert flow.snapshot().remaining == 10
    clock["t"] += 11
    final = flow.wait(5)
    assert final.state == jobs.FAILED and "a tiempo" in final.error


def test_registry_keeps_flows_between_reruns():
    flow = jobs.LoginFlow(sync=_fake_sync([]))
    flow_id = jobs.register(flow)
    assert jobs.get_flow(flow_id) is flow
    jobs.forget_flow(flow_id)
    assert jobs.get_flow(flow_id) is None and jobs.get_flow(None) is None


def test_login_flow_keeps_the_working_login_until_new_credentials_are_accepted(tmp_path):
    credentials.save("+34600000000", "1234")
    cookies = tmp_path / "tr_cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    api = FakeApi(statuses=("PENDING", "REJECTED"))
    flow = jobs.LoginFlow("+34611111111", "9999", session_factory=_factory(tmp_path, api),
                          sync=_fake_sync([])).start()
    assert flow.wait(5).state == jobs.FAILED
    assert credentials.load() == credentials.Credentials("+34600000000", "1234")
    assert cookies.exists() and "resume" not in api.calls

    api = FakeApi(statuses=("PENDING", "CONFIRMED"))
    flow = jobs.LoginFlow("+34611111111", "9999", session_factory=_factory(tmp_path, api),
                          sync=_fake_sync([])).start()
    assert flow.wait(5).state == jobs.DONE
    assert credentials.load() == credentials.Credentials("+34611111111", "9999")
    assert api.saved >= 1  # la sesión nueva sustituye a la anterior


def test_login_flow_warns_if_the_keyring_fails_after_login(tmp_path, monkeypatch):
    def broken(phone, pin):
        raise credentials.CredentialsError("sin almacén")

    monkeypatch.setattr(credentials, "save", broken)
    api = FakeApi(statuses=("PENDING", "CONFIRMED"))
    flow = jobs.LoginFlow("+34611111111", "9999", session_factory=_factory(tmp_path, api),
                          sync=_fake_sync([])).start()
    final = flow.wait(5)
    assert final.state == jobs.DONE and "Administrador de credenciales" in final.notice
