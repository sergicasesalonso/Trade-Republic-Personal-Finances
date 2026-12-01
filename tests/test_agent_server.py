import threading

from finanzas import config
from finanzas.agent import server


class FakeProc:
    def __init__(self, code=None, done=None):
        self.code = code
        self.done = done or threading.Event()
        self.terminated = False

    def poll(self):
        return self.code if self.done.is_set() else None

    def wait(self, timeout=None):
        self.done.wait(timeout)
        return self.code

    def terminate(self):
        self.terminated = True
        self.done.set()

    def kill(self):
        self.done.set()


def test_streamlit_command_is_local_and_headless(tmp_path):
    cmd = server.streamlit_command("py", 8600, tmp_path)
    assert cmd[:4] == ["py", "-m", "streamlit", "run"] and cmd[4].endswith("app.py")
    joined = " ".join(cmd)
    assert "--server.headless true" in joined and "--server.address 127.0.0.1" in joined
    assert "--server.port 8600" in joined and "gatherUsageStats false" in joined


def test_server_starts_once_on_a_free_port(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    started = []

    def popen(cmd, **kw):
        started.append((cmd, kw))
        return FakeProc()

    s = server.DashboardServer(python="py", root=tmp_path, popen=popen)
    url = s.start()
    assert url.startswith("http://127.0.0.1:") and s.alive()
    assert s.start() == url and len(started) == 1
    assert started[0][1]["cwd"] == str(tmp_path)
    proc = s.proc
    s.stop()
    assert proc.terminated and not s.alive()


def test_server_reports_a_crash(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    dead = FakeProc(code=1)
    dead.done.set()
    s = server.DashboardServer(python="py", root=tmp_path, popen=lambda cmd, **kw: dead)
    assert s.ensure(timeout=2) is False


def test_window_falls_back_to_the_browser_if_it_fails():
    opened = []
    failed = FakeProc(code=1)
    failed.done.set()
    w = server.WindowManager(python="py", popen=lambda cmd, **kw: failed, browser=opened.append,
                             focus=lambda: True)
    w.open("http://127.0.0.1:1/")
    for _ in range(100):
        if opened:
            break
        threading.Event().wait(0.02)
    assert opened == ["http://127.0.0.1:1/"]


def test_window_is_reused_or_replaced():
    procs, focused = [], []

    def popen(cmd, **kw):
        assert cmd[1:3] == ["-m", "finanzas.agent.window"]
        procs.append(FakeProc(code=0))
        return procs[-1]

    w = server.WindowManager(python="py", popen=popen, browser=lambda u: None, focus=lambda: focused.append(1))
    w.open("http://x/")
    w.open("http://x/")
    assert len(procs) == 1 and focused == [1]
    w.open("http://x/?conectar=1", replace=True)
    assert len(procs) == 2 and procs[0].terminated
    w.close()
    assert procs[1].terminated


def test_free_port():
    assert 0 < server.free_port() < 65536


def test_dashboard_command_opens_window_then_stops(tmp_path, monkeypatch):
    from finanzas.agent import dashboard, instance

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(instance, "running", lambda data_dir=None: False)

    class Srv:
        url = "http://127.0.0.1:1"
        proc = None
        stopped = False

        def ensure(self):
            return True

        def stop(self):
            self.stopped = True

    srv, opened, browsed = Srv(), [], []
    assert dashboard.main(server=srv, open_window=lambda argv: opened.append(argv) or 0, browser=browsed.append) == 0
    assert opened == [["http://127.0.0.1:1/"]] and browsed == [] and srv.stopped
    srv = Srv()
    dashboard.main(server=srv, open_window=lambda argv: 1, browser=browsed.append)
    assert browsed == ["http://127.0.0.1:1/"] and srv.stopped


def test_concurrent_starts_launch_a_single_server(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    started, gate = [], threading.Barrier(8)

    def popen(cmd, **kw):
        started.append(cmd)
        threading.Event().wait(0.05)  # el arranque tarda: otro hilo podría colarse
        return FakeProc()

    s = server.DashboardServer(python="py", root=tmp_path, popen=popen)

    def start():
        gate.wait()
        s.start()

    threads = [threading.Thread(target=start) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert len(started) == 1 and s.alive()
    s.stop()
