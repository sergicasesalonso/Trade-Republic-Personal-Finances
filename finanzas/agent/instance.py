"""Una sola instancia del agente.

La primera coge un cerrojo (``agent.lock``) y escucha órdenes en un puerto local
(127.0.0.1) que apunta en ``agent.json`` junto con un secreto aleatorio. Una
segunda instancia no coge el cerrojo: lee ese fichero y le pide a la primera
que abra la ventana.

Órdenes: ``open``, ``login`` (abrir la pantalla de conexión), ``sync``,
``ping`` y ``quit``.

``stop()`` cierra el agente y espera a que termine: lo usan install.ps1 y
uninstall.ps1, porque Windows no deja sobrescribir ni borrar los ficheros que
un proceso tiene abiertos.
"""

import json
import logging
import os
import secrets
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .. import config
from ..lock import SyncLock, process_alive

log = logging.getLogger("finanzas.agent")
COMMANDS = ("open", "login", "sync", "ping", "quit")


def _files(data_dir: Path | None) -> tuple[Path, Path]:
    d = Path(data_dir or config.DATA_DIR)
    return d / "agent.lock", d / "agent.json"


class Instance:
    def __init__(self, data_dir: Path | None = None):
        self.lock_path, self.info_path = _files(data_dir)
        self._lock = SyncLock(self.lock_path)
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._token = secrets.token_hex(16)
        self.port: int | None = None

    def acquire(self) -> bool:
        """True si esta es la primera instancia."""
        return self._lock.acquire()

    def serve(self, on_command: Callable[[str], None]) -> int:
        """Empieza a escuchar órdenes (en un hilo). Devuelve el puerto."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        sock.listen(4)
        sock.settimeout(0.5)
        self._sock, self.port = sock, sock.getsockname()[1]
        tmp = self.info_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"port": self.port, "token": self._token, "pid": os.getpid()}), encoding="utf-8")
        tmp.replace(self.info_path)
        self._thread = threading.Thread(target=self._loop, args=(on_command,), daemon=True, name="finanzas-control")
        self._thread.start()
        return self.port

    def _loop(self, on_command) -> None:
        while self._sock is not None:
            try:
                conn, _ = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(2)
                try:
                    line = conn.makefile("r", encoding="utf-8").readline().strip()
                    token, _, command = line.partition(" ")
                    if not secrets.compare_digest(token, self._token) or command not in COMMANDS:
                        conn.sendall(b"error\n")
                        continue
                    conn.sendall(b"ok\n")
                except OSError:
                    continue
            try:
                on_command(command)
            except Exception:  # noqa: BLE001 - una orden fallida no tumba el agente
                log.exception("Fallo al ejecutar la orden %s", command)

    def close(self) -> None:
        sock, self._sock = self._sock, None
        if sock is not None:
            sock.close()
        if self._thread is not None:
            self._thread.join(2)
        try:
            info = json.loads(self.info_path.read_text(encoding="utf-8"))
            if info.get("token") == self._token:
                self.info_path.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass
        self._lock.release()


def send(command: str, data_dir: Path | None = None, timeout: float = 3.0) -> bool:
    """Manda una orden a la instancia que está en marcha. False si no hay ninguna."""
    _, info_path = _files(data_dir)
    try:
        info = json.loads(info_path.read_text(encoding="utf-8"))
        with socket.create_connection(("127.0.0.1", int(info["port"])), timeout=timeout) as conn:
            conn.sendall(f"{info['token']} {command}\n".encode())
            return conn.makefile("r", encoding="utf-8").readline().strip() == "ok"
    except (OSError, ValueError, KeyError, TypeError):
        return False


def running(data_dir: Path | None = None) -> bool:
    """True si hay un agente en marcha (tiene el cerrojo)."""
    lock_path, _ = _files(data_dir)
    return SyncLock(lock_path).is_locked()


def _pid(data_dir: Path | None) -> int | None:
    _, info_path = _files(data_dir)
    try:
        return int(json.loads(info_path.read_text(encoding="utf-8"))["pid"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def stop(data_dir: Path | None = None, timeout: float = 15.0, poll: float = 0.2,
         alive: Callable[[int], bool] = process_alive) -> bool:
    """Pide al agente en marcha que se cierre y espera (como mucho ``timeout`` s) a
    que suelte el cerrojo y su proceso termine. True si ya no queda ninguno."""
    if not running(data_dir):
        return True
    pid = _pid(data_dir)
    send("quit", data_dir)
    deadline = time.monotonic() + timeout
    while True:
        if not running(data_dir) and (pid is None or not alive(pid)):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(poll)
