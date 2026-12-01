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
