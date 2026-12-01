import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from finanzas import lock as lock_module
from finanzas.lock import SyncLock

ROOT = Path(__file__).resolve().parent.parent


def test_lock_contention_in_the_same_process(tmp_path):
    a, b = SyncLock(tmp_path / "sync.lock"), SyncLock(tmp_path / "sync.lock")
    assert a.acquire()
    assert not b.acquire() and b.is_locked()
    a.release()
    assert not b.is_locked()
    with b:
        assert a.is_locked()


def test_lock_contention_between_processes(tmp_path):
    path = tmp_path / "sync.lock"
    holder = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(f"""
            import sys, time
            sys.path.insert(0, {str(ROOT)!r})
            from finanzas.lock import SyncLock
            lock = SyncLock({str(path)!r})
            assert lock.acquire()
            print("ok", flush=True)
            sys.stdin.readline()
        """)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "ok"
        assert SyncLock(path).is_locked()
        assert not SyncLock(path).acquire()
    finally:
        holder.stdin.write("\n")
        holder.stdin.flush()
        holder.wait(timeout=10)
    # Al terminar el proceso el cerrojo queda libre.
    assert not SyncLock(path).is_locked()
    lock = SyncLock(path)
    assert lock.acquire()
    lock.release()


def test_checking_the_lock_never_takes_it(tmp_path, monkeypatch):
    path = tmp_path / "sync.lock"
    holder = SyncLock(path)
    assert holder.acquire()
    holder.release()
    assert path.read_text(encoding="utf-8") == ""  # al soltarlo se borra el pid
    taken = []
    monkeypatch.setattr(lock_module, "_lock", lambda fh: taken.append(fh))
    assert not SyncLock(path).is_locked()
    assert not SyncLock(tmp_path / "no-existe.lock").is_locked()
    assert taken == []


@pytest.mark.skipif(os.name == "nt", reason="en Windows se mira el bloqueo del primer byte")
def test_a_stale_pid_is_not_a_lock(tmp_path):
    path = tmp_path / "sync.lock"
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    path.write_text(f"{dead.pid} 2026-01-01T00:00:00\n", encoding="utf-8")
    assert not SyncLock(path).is_locked()
    path.write_text(f"{os.getpid()} 2026-01-01T00:00:00\n", encoding="utf-8")
    assert SyncLock(path).is_locked()
