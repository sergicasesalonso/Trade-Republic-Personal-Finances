import json
import threading

from finanzas.agent import instance


def test_second_instance_forwards_commands_to_the_first(tmp_path):
    first = instance.Instance(tmp_path)
    assert first.acquire()
    got, done = [], threading.Event()

    def on_command(cmd):
        got.append(cmd)
        if len(got) == 2:
            done.set()

    port = first.serve(on_command)
    try:
        assert json.loads((tmp_path / "agent.json").read_text())["port"] == port
        second = instance.Instance(tmp_path)
        assert not second.acquire()
        assert instance.running(tmp_path)
        assert instance.send("open", tmp_path)
        assert instance.send("sync", tmp_path)
        assert done.wait(5) and got == ["open", "sync"]
        assert not instance.send("rm -rf", tmp_path)
    finally:
        first.close()
    assert not (tmp_path / "agent.json").exists()
    assert not instance.running(tmp_path)
    assert instance.Instance(tmp_path).acquire()


def test_stop_waits_until_the_agent_has_quit(tmp_path):
    first = instance.Instance(tmp_path)
    assert first.acquire()
    exited = threading.Event()

    def on_command(cmd):
        if cmd == "quit":  # como el agente: tarda un poco en cerrarse
            threading.Timer(0.3, lambda: (first.close(), exited.set())).start()

    first.serve(on_command)
    pid = json.loads((tmp_path / "agent.json").read_text())["pid"]
    checked = []

    def alive(p):
        checked.append(p)
        return not exited.is_set()

    assert instance.stop(tmp_path, timeout=5, poll=0.02, alive=alive)
    assert exited.is_set() and not instance.running(tmp_path) and set(checked) == {pid}


def test_stop_without_an_agent_and_with_one_that_does_not_quit(tmp_path):
    assert instance.stop(tmp_path, timeout=0.1)
    stuck = instance.Instance(tmp_path)
    assert stuck.acquire()
    stuck.serve(lambda cmd: None)
    try:
        assert not instance.stop(tmp_path, timeout=0.3, poll=0.05)
        assert instance.running(tmp_path)
    finally:
        stuck.close()


def test_process_alive():
    import os
    import subprocess
    import sys

    from finanzas.lock import process_alive

    assert process_alive(os.getpid())
    done = subprocess.Popen([sys.executable, "-c", "pass"])
    done.wait()
    assert not process_alive(done.pid)


def test_send_without_a_running_agent(tmp_path):
    assert not instance.send("open", tmp_path)
    (tmp_path / "agent.json").write_text(json.dumps({"port": 1, "token": "x"}))
    assert not instance.send("open", tmp_path, timeout=0.5)


def test_wrong_token_is_rejected(tmp_path):
    first = instance.Instance(tmp_path)
    first.acquire()
    got = []
    first.serve(got.append)
    try:
        info = json.loads((tmp_path / "agent.json").read_text())
        info["token"] = "otro"
        (tmp_path / "agent.json").write_text(json.dumps(info))
        assert not instance.send("quit", tmp_path)
        assert got == []
    finally:
        first.close()
