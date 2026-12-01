"""El agente con reloj, sincronización, avisos, servidor y ventana falsos."""

import threading
from datetime import datetime

import pytest

from finanzas import config, db, jobs, prefs
from finanzas.agent.app import Agent
from finanzas.service import ERROR, LOGIN_REQUIRED, OK, SyncResult
from finanzas.tr import credentials


class FakeNotifier:
    def __init__(self):
        self.shown = []
        self.fallback = None

    def show(self, title, body, on_click=None):
        self.shown.append((title, body, on_click))


class FakeServer:
    url = "http://127.0.0.1:9999"

    def __init__(self):
        self.ensured = 0

    def ensure(self, timeout=45.0):
        self.ensured += 1
        return True

    def stop(self):
        pass


class FakeWindows:
    def __init__(self):
        self.opened = []
        self.event = threading.Event()

    def open(self, url, replace=False):
        self.opened.append((url, replace))
        self.event.set()

    def close(self):
        pass


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "finanzas.db")
    monkeypatch.setattr(config, "LOCK_FILE", tmp_path / "sync.lock")
    return tmp_path


def _agent(results, start=datetime(2026, 11, 30, 7, 0), **kw):
    clock = Clock(start.timestamp())
    calls = []

    def sync(**kwargs):
        calls.append(kwargs)
        status = results.pop(0) if results else OK
        return SyncResult(status, new=1 if status == OK else 0)

    agent = Agent(clock=clock, sync=sync, notifier=FakeNotifier(), server=FakeServer(), windows=FakeWindows(), **kw)
    return agent, clock, calls


def _step(agent):
    agent.step()
    for t in threading.enumerate():
        if t.name == "finanzas-agent-sync":
            t.join(5)


def test_syncs_after_start_and_every_interval(env):
    prefs.put(prefs.DAILY_NOTIFY, False)
    agent, clock, calls = _agent([])
    _step(agent)
    assert calls == []
    clock.t += 60
    _step(agent)
    assert len(calls) == 1 and not agent.syncing
    clock.t += 2 * 3600
    _step(agent)
    assert len(calls) == 1
    clock.t += 3600
    _step(agent)
    assert len(calls) == 2


def test_login_required_prompts_once_per_12_hours(env):
    prefs.put(prefs.DAILY_NOTIFY, False)
    agent, clock, calls = _agent([LOGIN_REQUIRED] * 10)
    clock.t += 60
    _step(agent)
    titles = [s[0] for s in agent.notifier.shown]
    assert titles == ["Trade Republic necesita que confirmes el acceso"]
    assert agent.login_needed and "confirmar el acceso" in agent.status
    for _ in range(3):  # cada 3 h vuelve a intentarlo, pero no vuelve a avisar
        clock.t += 3 * 3600
        _step(agent)
    assert len(calls) == 4 and len(agent.notifier.shown) == 1
    clock.t += 3 * 3600  # ya han pasado 12 h desde el aviso
    _step(agent)
    assert len(agent.notifier.shown) == 2
    # Si el usuario lo pide desde el menú, avisa siempre.
    agent.sync_now(user=True, wait=True)
    assert len(agent.notifier.shown) == 3
    # El último aviso se guarda para no repetirlo tras reiniciar el agente.
    assert prefs.get(prefs.LOGIN_PROMPT_LAST) == clock.t


def test_clicking_the_prompt_starts_the_login_and_then_syncs(env):
    prefs.put(prefs.DAILY_NOTIFY, False)
    credentials.save("+34600000000", "1234")
    flows = []

    class FakeFlow:
        def __init__(self, **kw):
            self.kw = kw
            flows.append(self)

        def start(self):
            on_change = self.kw["on_change"]
            on_change(jobs.FlowState(jobs.WAITING))
            on_change(jobs.FlowState(jobs.SYNCING, "Descargando…"))
            on_change(jobs.FlowState(jobs.DONE, result=SyncResult(OK, new=2)))
            return self

        def snapshot(self):
            return jobs.FlowState(jobs.DONE)

        def cancel(self):
            pass

    agent, clock, _ = _agent([LOGIN_REQUIRED], login_flow=FakeFlow)
    clock.t += 60
    _step(agent)
    on_click = agent.notifier.shown[0][2]
    on_click()
    assert flows and flows[0].kw["full"] is False
    titles = [s[0] for s in agent.notifier.shown]
    assert titles[1] == "Confirma en la app de Trade Republic" and titles[-1] == "Acceso confirmado"
    assert not agent.login_needed and not agent.syncing


def test_authenticator_code_opens_the_login_screen(env):
    credentials.save("+34600000000", "1234")
    cancelled = []

    class CodeFlow:
        def __init__(self, **kw):
            self.kw = kw

        def start(self):
            self.kw["on_change"](jobs.FlowState(jobs.NEED_CODE))

        def snapshot(self):
            return jobs.FlowState(jobs.CANCELLED)

        def cancel(self):
            cancelled.append(True)

    agent, _, _ = _agent([], login_flow=CodeFlow)
    agent.confirm_access()
    assert agent.windows.event.wait(5)
    assert cancelled and agent.windows.opened == [("http://127.0.0.1:9999/?conectar=1", True)]


def test_without_credentials_confirm_opens_the_login_screen(env):
    agent, _, _ = _agent([], login_flow=lambda **kw: pytest.fail("no debe iniciar el login"))
    agent.confirm_access()
    assert agent.windows.event.wait(5)
    assert agent.windows.opened[0][0].endswith("/?conectar=1")


def test_errors_back_off(env):
    prefs.put(prefs.DAILY_NOTIFY, False)
    agent, clock, calls = _agent([ERROR, ERROR, OK])
    clock.t += 60
    _step(agent)
    assert agent.scheduler.failures == 1
    clock.t += 299
    _step(agent)
    assert len(calls) == 1
    clock.t += 2
    _step(agent)
    assert len(calls) == 2 and agent.scheduler.failures == 2
    assert agent.notifier.shown == []  # los errores automáticos no molestan


def _month_data(spent):
    with db.connect(config.DB_PATH) as conn:
        db.upsert_transactions(conn, [{"id": "a", "timestamp": "2026-11-02T10:00:00", "date": "2026-11-02",
                                       "title": "Mercadona", "subtitle": "", "amount": -spent, "currency": "EUR",
                                       "event_type": "CARD_SUCCESSFUL_TRANSACTION"}])
        db.set_budget(conn, "*", db.TOTAL, 1000)


def test_daily_notification_once_at_the_chosen_hour(env):
    _month_data(100)
    prefs.put(prefs.DAILY_NOTIFY_HOUR, 9)
    agent, clock, _ = _agent([], start=datetime(2026, 11, 30, 8, 58))
    agent.check_daily()
    assert agent.notifier.shown == []
    clock.t = datetime(2026, 11, 30, 9, 1).timestamp()
    agent.check_daily()
    agent.check_daily()
    assert len(agent.notifier.shown) == 1 and agent.notifier.shown[0][0].startswith("Hoy puedes gastar")
    prefs.put(prefs.DAILY_NOTIFY, False)
    clock.t = datetime(2026, 12, 1, 9, 1).timestamp()
    agent.check_daily()
    assert len(agent.notifier.shown) == 1


def test_budget_alerts_after_sync(env):
    prefs.put(prefs.DAILY_NOTIFY, False)
    _month_data(850)
    agent, _, _ = _agent([], start=datetime(2026, 11, 20, 12, 0))
    agent.after_sync(SyncResult(OK))
    agent.after_sync(SyncResult(OK))
    assert [s[0] for s in agent.notifier.shown] == ["Llevas el 80 % del presupuesto del mes"]
    assert prefs.get(prefs.BUDGET_ALERTS_SENT) == {"month": "2026-11", "sent": [80]}


def test_commands(env):
    agent, _, calls = _agent([])
    agent.handle_command("open")
    assert agent.windows.event.wait(5) and agent.windows.opened[0] == ("http://127.0.0.1:9999/", False)
    agent.handle_command("sync")
    for t in threading.enumerate():
        if t.name == "finanzas-agent-sync":
            t.join(5)
    assert len(calls) == 1 and agent.notifier.shown[-1][1].startswith("Sincronizado")


def test_daily_notification_at_midnight(env):
    _month_data(100)
    prefs.put(prefs.DAILY_NOTIFY_HOUR, 0)
    agent, clock, _ = _agent([], start=datetime(2026, 11, 30, 0, 5))
    agent.check_daily()
    assert len(agent.notifier.shown) == 1
    clock.t = datetime(2026, 12, 1, 9, 1).timestamp()  # a las 9 ya no toca
    agent.check_daily()
    assert len(agent.notifier.shown) == 1
