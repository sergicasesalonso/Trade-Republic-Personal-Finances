"""Trabajos en segundo plano para el panel y el agente: sincronizar e iniciar sesión.

``run_sync`` y el login de Trade Republic bloquean (usan ``asyncio.run`` y
esperan a que se confirme en el móvil), así que se ejecutan en un hilo. La
interfaz solo consulta ``snapshot()`` de vez en cuando.

Los objetos viven a nivel de módulo (``SYNC`` y el registro de logins), así que
sobreviven a las re-ejecuciones de Streamlit.
"""

import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from . import service
from .service import ERROR, SyncResult
from .tr import credentials
from .tr.session import ConnectionProblem, CredentialsRejected, LoginCancelled, LoginError, LoginExpired

# --- Sincronización --------------------------------------------------------


class SyncJob:
    """Una sincronización en un hilo. ``seq`` sube cada vez que termina una."""

    def __init__(self, runner: Callable[..., SyncResult] | None = None):
        self._runner = runner
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.running = False
        self.message = ""
        self.result: SyncResult | None = None
        self.seq = 0

    def start(self, full: bool = False) -> bool:
        """Empieza a sincronizar. False si ya había una en marcha en este proceso."""
        with self._lock:
            if self.running:
                return False
            self.running, self.message = True, "Conectando con Trade Republic…"
        self._thread = threading.Thread(target=self._run, args=(full,), daemon=True, name="finanzas-sync")
        self._thread.start()
        return True

    def _status(self, message: str) -> None:
        if message:
            self.message = message

    def _run(self, full: bool) -> None:
        runner = self._runner or service.run_sync
        try:
            result = runner(full=full, on_status=self._status)
        except Exception as e:  # noqa: BLE001 - run_sync no lanza, pero un fallo aquí no debe colgar la UI
            result = SyncResult(ERROR, message=str(e) or type(e).__name__)
        with self._lock:
            self.result, self.running = result, False
            self.seq += 1

    def wait(self, timeout: float | None = None) -> bool:
        t = self._thread
        if t is not None:
            t.join(timeout)
        return not self.running

    def snapshot(self) -> dict:
        with self._lock:
            return {"running": self.running, "message": self.message, "result": self.result, "seq": self.seq}


SYNC = SyncJob()


# --- Inicio de sesión ------------------------------------------------------

STARTING, WAITING, NEED_CODE, CHECKING_CODE, SYNCING, DONE, FAILED, CANCELLED = (
    "starting", "waiting", "need_code", "checking_code", "syncing", "done", "failed", "cancelled")
FINISHED = (DONE, FAILED, CANCELLED)
EXPIRED_TEXT = "No has confirmado el acceso a tiempo; vuelve a intentarlo."


@dataclass
class FlowState:
    state: str
    message: str = ""
    error: str = ""
    remaining: float | None = None   # segundos hasta que caduque la petición de login
    result: SyncResult | None = None
    notice: str = ""

    @property
    def finished(self) -> bool:
        return self.state in FINISHED


class LoginFlow:
    """Login completo en un hilo: credenciales, confirmación en el móvil (o código) y
    la primera sincronización.

    - ``phone``/``pin``: si se pasan, se empieza un login nuevo con ellos y solo se
      guardan en el almacén seguro (sustituyendo la sesión anterior) cuando Trade
      Republic los acepta; si no, se usan los guardados.
    - ``session_factory(creds)``: crea la ``TRSession`` (los tests pasan una falsa).
    - ``sync``: la función de sincronización (``service.run_sync``).
    """

    def __init__(self, phone: str | None = None, pin: str | None = None, *,
                 session_factory: Callable | None = None, sync: Callable[..., SyncResult] | None = None,
                 timeout: float = service.LOGIN_TIMEOUT, full: bool = True,
                 on_change: Callable[[FlowState], None] | None = None,
                 clock: Callable[[], float] = time.time):
        self.phone, self.pin = (phone or "").strip(), (pin or "").strip()
        self._factory = session_factory
        self._sync = sync
        self.timeout = timeout
        self.full = full
        self._on_change = on_change
        self._clock = clock
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._code_ready = threading.Event()
        self._code = ""
        self._expires_at: float | None = None
        self._state = FlowState(STARTING, "Conectando con Trade Republic…")
        self._thread: threading.Thread | None = None

    # --- API para la interfaz -----------------------------------------------

    def start(self) -> "LoginFlow":
        self._thread = threading.Thread(target=self._run, daemon=True, name="finanzas-login")
        self._thread.start()
        return self

    def snapshot(self) -> FlowState:
        with self._lock:
            s = self._state
            remaining = None
            if self._expires_at is not None and not s.finished:
                remaining = max(self._expires_at - self._clock(), 0.0)
            return FlowState(s.state, s.message, s.error, remaining, s.result, s.notice)

    def submit_code(self, code: str) -> None:
        self._code = (code or "").strip()
        self._code_ready.set()

    def cancel(self) -> None:
        self._cancel.set()
        self._code_ready.set()

    def wait(self, timeout: float | None = None) -> FlowState:
        if self._thread is not None:
            self._thread.join(timeout)
        return self.snapshot()

    # --- Hilo -----------------------------------------------------------------

    def _set(self, state: str, message: str = "", error: str = "", **extra) -> None:
        with self._lock:
            notice = extra.pop("notice", self._state.notice)
            self._state = FlowState(state, message, error, None, extra.get("result"), notice)
            snap = self._state
        if self._on_change:
            try:
                self._on_change(snap)
            except Exception:  # noqa: BLE001 - un fallo del observador no rompe el login
                pass

    def _session(self, creds):
        if self._factory is not None:
            return self._factory(creds)
        from .tr.session import TRSession

        return TRSession(creds)

    def _credentials(self):
        """Credenciales nuevas, solo en memoria hasta que Trade Republic las acepte."""
        if not (self.phone or self.pin):
            return None
        return credentials.Credentials(self.phone, self.pin)

    def _remember(self, creds) -> None:
        try:
            credentials.save(creds.phone, creds.pin)
        except credentials.CredentialsError:
            with self._lock:  # el aviso se muestra con el siguiente estado
                self._state.notice = ("No se han podido guardar el teléfono y el PIN en el Administrador de "
                                      "credenciales: se usarán solo mientras la app esté abierta.")

    def _wait_for_code(self, session) -> None:
        error = ""
        while True:
            self._set(NEED_CODE, "Introduce el código de tu app de autenticación.", error)
            while not self._code_ready.wait(0.25):
                if self._expires_at is not None and self._clock() >= self._expires_at:
                    raise TimeoutError("El código ha caducado.")
            self._code_ready.clear()
            if self._cancel.is_set():
                raise LoginCancelled("Login cancelado.")
            self._set(CHECKING_CODE, "Comprobando el código…")
            try:
                session.submit_code(self._code)
                return
            except LoginError:
                error = "El código no es correcto. Prueba otra vez."

    def _poll(self, remaining: float) -> bool:
        return not self._cancel.is_set()

    def _run(self) -> None:
        session = None
        try:
            if self.phone or self.pin:
                if not (self.phone and self.pin):
                    raise ValueError("Hacen falta el teléfono y el PIN.")
            creds = self._credentials()
            session = self._session(creds)
            if not session.has_credentials:
                raise ValueError("Introduce tu teléfono y tu PIN de Trade Republic.")
            # Credenciales nuevas: login nuevo. La sesión guardada no se toca hasta que
            # Trade Republic acepte el login (entonces pytr la sobrescribe con la nueva).
            resumed = creds is None and session.resume()
            if not resumed:
                if self._cancel.is_set():
                    raise LoginCancelled("Login cancelado.")
                challenge = session.start_login()
                with self._lock:
                    self._expires_at = min(challenge.expires_at, self._clock() + self.timeout)
                if challenge.needs_code:
                    self._wait_for_code(session)
                else:
                    self._set(WAITING, "Abre la app de Trade Republic y confirma el acceso")
                    remaining = max((self._expires_at or 0) - self._clock(), 1.0)
                    session.wait_for_confirmation(timeout=remaining, poll_cb=self._poll)
            with self._lock:
                self._expires_at = None
            if creds is not None:
                self._remember(creds)
            self._set(SYNCING, "Descargando tus movimientos…")
            sync = self._sync or service.run_sync
            result = sync(full=self.full, session=session,
                          on_status=lambda m: m and self._set(SYNCING, m))
            self._set(DONE, result.message, result=result)
            session = None  # run_sync ya ha cerrado la conexión
        except LoginCancelled:
            self._set(CANCELLED, "Cancelado.")
        except (TimeoutError, LoginExpired):
            self._set(FAILED, error=EXPIRED_TEXT)
        except credentials.CredentialsError as e:
            self._set(FAILED, error=str(e))
        except CredentialsRejected:
            self._set(FAILED, error="Trade Republic no acepta el teléfono o el PIN. Revísalos y vuelve a intentarlo.")
        except LoginError as e:
            self._set(FAILED, error=f"Trade Republic ha rechazado el acceso: {e}")
        except ConnectionProblem as e:
            self._set(FAILED, error=f"{e}. Comprueba la conexión a internet.")
        except ValueError as e:
            self._set(FAILED, error=str(e))
        except Exception as e:  # noqa: BLE001 - cualquier fallo termina el flujo con un mensaje
            self._set(FAILED, error=f"Algo ha fallado: {e}")
        finally:
            if session is not None:
                try:
                    session.close()
                except Exception:  # noqa: BLE001
                    pass


_FLOWS: dict[str, LoginFlow] = {}
_FLOWS_LOCK = threading.Lock()


def register(flow: LoginFlow) -> str:
    """Guarda el login en el registro del proceso y devuelve su id."""
    flow_id = uuid.uuid4().hex
    with _FLOWS_LOCK:
        for old_id in [k for k, f in _FLOWS.items() if f.snapshot().finished]:
            _FLOWS.pop(old_id, None)
        _FLOWS[flow_id] = flow
    return flow_id


def get_flow(flow_id: str | None) -> LoginFlow | None:
    if not flow_id:
        return None
    with _FLOWS_LOCK:
        return _FLOWS.get(flow_id)


def forget_flow(flow_id: str | None) -> None:
    with _FLOWS_LOCK:
        flow = _FLOWS.pop(flow_id or "", None)
    if flow is not None:
        flow.cancel()
