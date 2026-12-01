"""El panel (Streamlit) como proceso hijo en un puerto local libre, y su ventana.

- ``DashboardServer`` arranca ``streamlit run app.py`` sin abrir el navegador,
  escuchando solo en 127.0.0.1, y espera a que responda.
- ``WindowManager`` abre la ventana nativa (``python -m finanzas.agent.window``)
  en otro proceso; si pywebview falla, abre el navegador por defecto.
"""

import logging
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from collections.abc import Callable
from pathlib import Path

from .. import config, logs

log = logging.getLogger("finanzas.agent")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
WINDOW_TITLE = "Finanzas"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def streamlit_command(python: str, port: int, root: Path) -> list[str]:
    return [python, "-m", "streamlit", "run", str(root / "app.py"),
            "--server.headless", "true", "--server.address", "127.0.0.1", "--server.port", str(port),
            "--browser.gatherUsageStats", "false", "--server.runOnSave", "false",
            "--server.fileWatcherType", "none", "--global.developmentMode", "false"]


class DashboardServer:
    def __init__(self, python: str | None = None, root: Path | None = None, port: int | None = None,
                 popen: Callable = subprocess.Popen):
        self.python = python or sys.executable
        self.root = Path(root or config.ROOT)
        self.port = port
        self._popen = popen
        self.proc: subprocess.Popen | None = None
        self._log = None
        self._start_lock = threading.Lock()  # el agente puede pedir el panel desde varios hilos a la vez

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self) -> str:
        with self._start_lock:
            return self._start()

    def _start(self) -> str:
        if self.alive():
            return self.url
        self.port = self.port if self.port and self.proc is None else free_port()
        logs.log_dir().mkdir(parents=True, exist_ok=True)
        if self._log is not None:  # el proceso anterior murió: se reabre el registro
            self._log.close()
        self._log = open(logs.log_dir() / "dashboard.log", "ab")  # se cierra en stop()
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "STREAMLIT_BROWSER_GATHER_USAGE_STATS": "false"}
        log.info("Arrancando el panel en %s", self.url)
        self.proc = self._popen(streamlit_command(self.python, self.port, self.root), cwd=str(self.root),
                                stdout=self._log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                env=env, creationflags=NO_WINDOW)
        return self.url

    def ready(self) -> bool:
        try:
            with urllib.request.urlopen(f"{self.url}/_stcore/health", timeout=2) as r:
                return r.status == 200
        except OSError:
            return False

    def ensure(self, timeout: float = 45.0) -> bool:
        """Arranca el servidor si hace falta y espera a que responda."""
        self.start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.ready():
                return True
            if not self.alive():
                log.error("El panel se ha cerrado al arrancar (ver dashboard.log)")
                return False
            time.sleep(0.3)
        return False

    def stop(self) -> None:
        with self._start_lock:
            proc, self.proc = self.proc, None
            log_file, self._log = self._log, None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
        if log_file is not None:
            log_file.close()


def focus_window(title: str = WINDOW_TITLE) -> bool:
    """Trae al frente la ventana ya abierta (solo Windows)."""
    if os.name != "nt":
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, title)
        if not hwnd:
            return False
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return True
    except (OSError, AttributeError):
        return False


class WindowManager:
    """Una ventana del panel en su propio proceso."""

    FAIL_FAST = 20.0  # si el proceso de la ventana muere antes de esto con error, se usa el navegador

    def __init__(self, python: str | None = None, popen: Callable = subprocess.Popen,
                 browser: Callable[[str], object] = webbrowser.open, focus: Callable[[], bool] = focus_window):
        self.python = python or sys.executable
        self._popen = popen
        self._browser = browser
        self._focus = focus
        self.proc = None

    def is_open(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def open(self, url: str, replace: bool = False) -> None:
        if self.is_open():
            if not replace:
                self._focus()
                return
            self.close()
        log.info("Abriendo la ventana: %s", url)
        try:
            proc = self._popen([self.python, "-m", "finanzas.agent.window", url], cwd=str(config.ROOT),
                               stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        except OSError:
            log.exception("No se ha podido abrir la ventana; se usa el navegador")
            self._browser(url)
            return
        self.proc = proc
        threading.Thread(target=self._watch, args=(proc, url, time.monotonic()), daemon=True,
                         name="finanzas-window").start()

    def _watch(self, proc, url: str, started: float) -> None:
        code = proc.wait()
        if code not in (0, None) and time.monotonic() - started < self.FAIL_FAST:
            log.warning("La ventana nativa ha fallado (código %s); se abre el navegador", code)
            self._browser(url)

    def close(self) -> None:
        proc, self.proc = self.proc, None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
