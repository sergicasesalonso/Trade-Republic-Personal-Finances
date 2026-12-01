"""``finanzas agent``: el icono de la bandeja del sistema que mantiene los datos al día.

- Sincroniza al arrancar, cada N horas y al volver de la suspensión (``Scheduler``).
- Si Trade Republic pide confirmar el acceso, avisa (como mucho cada 12 h) y, al
  pulsar el aviso, envía la petición al móvil y espera la confirmación.
- Avisos opcionales: lo que puedes gastar hoy y el 80 % / 100 % del presupuesto.
- Arranca el panel (Streamlit) como proceso hijo y lo abre en una ventana nativa.
- Una sola instancia: si ya hay una, le pide que abra la ventana y termina.
"""

import argparse
import logging
import threading
import time
from collections.abc import Callable
from datetime import datetime

from .. import config, jobs, logs, prefs, service
from ..service import LOGIN_REQUIRED, OK
from . import alerts, autostart, instance
from .scheduler import Scheduler, Timing
from .server import DashboardServer, WindowManager
from .toast import Notifier, register_app_id

log = logging.getLogger("finanzas.agent")
TRAY_ICON = config.ROOT / "assets" / "icon" / "tray-64.png"


def _ago(iso: str | None) -> str:
    from ..ui.status import ago

    return ago(iso)


class Agent:
    def __init__(self, *, clock: Callable[[], float] = time.time, sync: Callable | None = None,
                 notifier: Notifier | None = None, server: DashboardServer | None = None,
                 windows: WindowManager | None = None, login_flow: Callable[..., jobs.LoginFlow] = jobs.LoginFlow,
                 timing: Timing | None = None):
        self.clock = clock
        self._sync = sync or service.run_sync
        self.notifier = notifier or Notifier()
        self.server = server or DashboardServer()
        self.windows = windows or WindowManager()
        self._login_flow = login_flow
        now = clock()
        self.scheduler = Scheduler(now, prefs.sync_interval_hours(), timing,
                                   last_login_prompt=_float(prefs.get(prefs.LOGIN_PROMPT_LAST)))
        self.timing = self.scheduler.t
        self.syncing = False
        self.status = ""
        self.flow: jobs.LoginFlow | None = None
        self.icon = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._refresh_status()

    # --- Estado visible ---------------------------------------------------------

    @property
    def login_needed(self) -> bool:
        return self.scheduler.login_needed

    def last_sync_label(self) -> str:
        last = service.last_sync(status=OK)
        return f"Última sincronización: {_ago(last['finished_at']) if last else 'nunca'}"

    def _refresh_status(self) -> None:
        if self.syncing:
            self.status = "Sincronizando…"
        elif self.login_needed:
            self.status = "Hay que confirmar el acceso a Trade Republic"
        else:
            last = service.last_sync(status=OK)
            self.status = f"Actualizado {_ago(last['finished_at'])}" if last else "Aún no se ha sincronizado"
        if self.icon is not None:
            self.icon.title = f"Finanzas · {self.status}"[:120]
            try:
                self.icon.update_menu()
            except Exception:  # noqa: BLE001 - algunos backends no lo permiten
                pass

    # --- Bucle --------------------------------------------------------------------

    def step(self) -> None:
        """Una vuelta del bucle (cada minuto o cuando se pide algo)."""
        now = self.clock()
        hours = prefs.sync_interval_hours()
        if abs(hours * 3600 - self.scheduler.interval) > 1:
            self.scheduler.set_interval(hours, now)
        due, woke = self.scheduler.tick(now)
        if woke:
            log.info("El PC ha vuelto de la suspensión")
        if due and not self.syncing:
            self.sync_now()
        self.check_daily()
        self._refresh_status()

    def loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.step()
            except Exception:  # noqa: BLE001 - el bucle no debe morir nunca
                log.exception("Fallo en el bucle del agente")
            self._wake.wait(self.timing.tick)
            self._wake.clear()

    # --- Sincronización -------------------------------------------------------------

    def sync_now(self, user: bool = False, wait: bool = False) -> threading.Thread | None:
        with self._lock:
            if self.syncing:
                return None
            self.syncing = True
        self._refresh_status()
        t = threading.Thread(target=self._run_sync, args=(user,), daemon=True, name="finanzas-agent-sync")
        t.start()
        if wait:
            t.join()
        return t

    def _run_sync(self, user: bool) -> None:
        log.info("Sincronizando (%s)", "a petición" if user else "automático")
        try:
            result = self._sync(on_status=None)
        except Exception as e:  # noqa: BLE001
            result = service.SyncResult(service.ERROR, message=str(e))
        log.info("Resultado: %s %s", result.status, result.message)
        self.syncing = False
        self.after_sync(result, user)

    def after_sync(self, result: service.SyncResult, user: bool = False) -> None:
        self.scheduler.record(result.status, self.clock())
        if result.status == OK:
            self.check_budget()
            if user:
                from ..ui.status import result_text

                self.notifier.show("Finanzas", result_text(result))
        elif result.status == LOGIN_REQUIRED:
            self.prompt_login(user_requested=user)
        elif user:
            from ..ui.status import result_text

            self.notifier.show("Finanzas", result_text(result))
        self._refresh_status()

    # --- Login ------------------------------------------------------------------------

    def prompt_login(self, user_requested: bool = False) -> bool:
        """Avisa de que hay que confirmar el acceso (como mucho cada 12 h)."""
        now = self.clock()
        if not self.scheduler.should_prompt_login(now, user_requested):
            return False
        self.scheduler.prompted(now)
        prefs.put(prefs.LOGIN_PROMPT_LAST, now)
        self.notifier.show("Trade Republic necesita que confirmes el acceso",
                           "Pulsa aquí y confirma el acceso en la app de Trade Republic del móvil.",
                           on_click=self.confirm_access)
        return True

    def confirm_access(self) -> None:
        """Envía la petición de acceso al móvil y espera la confirmación (en un hilo)."""
        if self.flow is not None and not self.flow.snapshot().finished:
            return
        from ..tr import credentials

        if credentials.load() is None:  # sin teléfono ni PIN: hay que pasar por la pantalla de conexión
            self.open_window(login=True)
            return
        log.info("Iniciando el acceso a Trade Republic")
        self.flow = self._login_flow(full=False, on_change=self._on_flow, sync=self._sync)
        self.flow.start()

    def _on_flow(self, s: jobs.FlowState) -> None:
        if s.state == jobs.WAITING:
            self.notifier.show("Confirma en la app de Trade Republic",
                               "Abre la app de Trade Republic en el móvil y confirma el acceso.")
        elif s.state == jobs.NEED_CODE:
            # Hace falta el código de la app de autenticación: se pide en la ventana.
            if self.flow is not None:
                self.flow.cancel()
            self.open_window(login=True)
        elif s.state == jobs.SYNCING:
            self.syncing = True
            self._refresh_status()
        elif s.state == jobs.DONE and s.result is not None:
            self.syncing = False
            self.after_sync(s.result)
            if s.result.status == OK:
                from ..ui.status import result_text

                self.notifier.show("Acceso confirmado", result_text(s.result))
        elif s.state == jobs.FAILED:
            self.syncing = False
            self.notifier.show("No se ha podido confirmar el acceso", s.error)
            self._refresh_status()

    # --- Avisos -------------------------------------------------------------------------

    def check_daily(self) -> None:
        if not prefs.get(prefs.DAILY_NOTIFY):
            return
        now = datetime.fromtimestamp(self.clock())
        hour = _hour(prefs.get(prefs.DAILY_NOTIFY_HOUR))
        if not alerts.daily_due(now, hour, prefs.get(prefs.DAILY_NOTIFY_LAST)):
            return
        prefs.put(prefs.DAILY_NOTIFY_LAST, now.date().isoformat())
        notice = alerts.daily_notice(alerts.current_plan(today=now.date()))
        if notice:
            self.notifier.show(notice.title, notice.body, on_click=self.open_window)

    def check_budget(self) -> None:
        if not prefs.get(prefs.BUDGET_ALERTS):
            return
        today = datetime.fromtimestamp(self.clock()).date()
        notices, state = alerts.budget_alerts(alerts.current_plan(today=today), prefs.get(prefs.BUDGET_ALERTS_SENT))
        prefs.put(prefs.BUDGET_ALERTS_SENT, state or None)
        for n in notices:
            self.notifier.show(n.title, n.body, on_click=self.open_window)

    # --- Ventana ----------------------------------------------------------------------------

    def open_window(self, login: bool = False) -> None:
        def run():
            if not self.server.ensure():
                self.notifier.show("Finanzas", "No se ha podido abrir el panel. Revisa logs/dashboard.log.")
                return
            url = self.server.url + ("/?conectar=1" if login else "/")
            self.windows.open(url, replace=login)
        threading.Thread(target=run, daemon=True, name="finanzas-open").start()

    def handle_command(self, command: str) -> None:
        if command == "open":
            self.open_window()
        elif command == "login":
            self.open_window(login=True)
        elif command == "sync":
            self.sync_now(user=True)
        elif command == "quit":
            self.quit()

    # --- Bandeja del sistema ------------------------------------------------------------------

    def menu(self):
        import pystray

        item = pystray.MenuItem
        return pystray.Menu(
            item("Abrir Finanzas", lambda: self.open_window(), default=True),
            item("Sincronizar ahora", lambda: self.sync_now(user=True), enabled=lambda _: not self.syncing),
            item("Confirmar acceso", lambda: self.confirm_access(), visible=lambda _: self.login_needed),
            item(lambda _: self.last_sync_label(), None, enabled=False),
            pystray.Menu.SEPARATOR,
            item("Iniciar con Windows", lambda: self.toggle_autostart(), checked=lambda _: autostart.is_enabled(),
                 visible=autostart.startup_dir() is not None),
            item("Salir", lambda: self.quit()),
        )

    def toggle_autostart(self) -> None:
        try:
            autostart.set_enabled(not autostart.is_enabled())
        except Exception:  # noqa: BLE001
            log.exception("No se ha podido cambiar el inicio con Windows")
            self.notifier.show("Finanzas", "No se ha podido cambiar el inicio con Windows.")
        self._refresh_status()

    def run(self, open_window: bool = True) -> None:
        """Muestra el icono y se queda en el bucle de la bandeja hasta «Salir»."""
        import pystray
        from PIL import Image

        self.icon = pystray.Icon("Finanzas", Image.open(TRAY_ICON), "Finanzas", self.menu())
        self.notifier.fallback = lambda title, body: self.icon.notify(body, title)

        def setup(icon):
            icon.visible = True
            self._refresh_status()
            threading.Thread(target=self.loop, daemon=True, name="finanzas-agent-loop").start()
            if open_window:
                self.open_window()  # ya arranca el panel
            else:
                threading.Thread(target=self.server.ensure, daemon=True, name="finanzas-server").start()

        self.icon.run(setup=setup)

    def quit(self) -> None:
        log.info("Saliendo")
        self._stop.set()
        self._wake.set()
        if self.flow is not None:
            self.flow.cancel()
        self.windows.close()
        self.server.stop()
        if self.icon is not None:
            self.icon.stop()


def _hour(value, default: int = 9) -> int:
    """Hora del aviso diario; las 0:00 son una hora válida."""
    if value is None:
        return default
    try:
        return int(value) % 24
    except (TypeError, ValueError):
        return default


def _float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="finanzas agent")
    parser.add_argument("--background", action="store_true", help="no abrir la ventana al arrancar")
    args = parser.parse_args(argv)
    logs.setup("agent.log")
    inst = instance.Instance()
    if not inst.acquire():
        log.info("Ya hay un agente en marcha")
        if not args.background:
            instance.send("open")
        return 0
    try:
        register_app_id()
        agent = Agent()
        inst.serve(agent.handle_command)
        log.info("Agente iniciado (datos en %s)", config.DATA_DIR)
        agent.run(open_window=not args.background)
    finally:
        inst.close()
    return 0
