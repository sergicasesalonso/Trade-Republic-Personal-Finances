import subprocess
import sys
import textwrap
from pathlib import Path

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
        assert not SyncLock(path).acquire()
    finally:
        holder.stdin.write("\n")
        holder.stdin.flush()
        holder.wait(timeout=10)
    # Al terminar el proceso el cerrojo queda libre.
    lock = SyncLock(path)
    assert lock.acquire()
    lock.release()
