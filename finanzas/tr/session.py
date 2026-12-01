"""Sesión con Trade Republic (login web v2 de pytr), utilizable desde la app o el agente.

Flujo:

1. ``resume()``: reutiliza la sesión guardada en ``tr_cookies.txt`` (no envía
   ninguna notificación al móvil). Si vale, ya se puede sincronizar.
2. Si no, ``start_login()`` inicia un login nuevo: Trade Republic envía una
   notificación a la app del móvil. El ``LoginChallenge`` dice si además hace
   falta un código de una app de autenticación.
3. ``wait_for_confirmation()`` espera a que se confirme en el móvil, o
   ``submit_code(code)`` envía el código de la app de autenticación.

Nada de esto escribe en la terminal ni pide datos por teclado.
"""

import asyncio
import shutil
import time
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from http.cookiejar import LoadError, MozillaCookieJar
from pathlib import Path

import requests
from requests.structures import CaseInsensitiveDict

from .. import config, logs
from . import credentials as creds_store
from .credentials import Credentials

HTTP_TIMEOUT = 20.0  # segundos por petición HTTP
PYTR_DIR = Path.home() / ".pytr"


class LoginRequired(RuntimeError):
    """No hay sesión válida: hay que iniciar sesión (y confirmarla en el móvil)."""


class LoginError(RuntimeError):
    """Trade Republic ha rechazado el login o ha caducado."""


class LoginCancelled(LoginError):
    pass


class LoginExpired(LoginError):
    """La petición de login ha caducado sin que se confirmara en el móvil."""


class CredentialsRejected(LoginError):
    """Trade Republic no acepta el teléfono o el PIN."""


_EXPIRED_STATUSES = {"EXPIRED", "TIMEOUT", "TIMED_OUT", "PROCESS_GONE", "GONE"}


class ConnectionProblem(RuntimeError):
    """No se ha podido hablar con Trade Republic (red, tiempo de espera...)."""


@dataclass(frozen=True)
class LoginChallenge:
    needs_code: bool   # True: hace falta el código de la app de autenticación
    expires_at: float  # instante (time.time()) en que caduca la petición de login

    @property
    def expires_in(self) -> float:
        return max(self.expires_at - time.time(), 0.0)


class _TimeoutSession(requests.Session):
    """``requests.Session`` con tiempo de espera por defecto (pytr no pone ninguno)."""

    def request(self, *args, **kwargs):
        kwargs.setdefault("timeout", HTTP_TIMEOUT)
        return super().request(*args, **kwargs)


def cookie_file_ok(path: Path) -> bool:
    """True si el fichero de cookies se puede leer (solo se comprueba el formato)."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # cookiejar avisa ("bug!") antes de lanzar LoadError
            MozillaCookieJar(str(path)).load(ignore_discard=True)
        return True
    except (LoadError, OSError, UnicodeDecodeError):
        return False


def repair_cookie_file(path: Path) -> Path | None:
    """Aparta un fichero de cookies mal formado (lo renombra a ``.corrupt``).

    pytr no se recupera si el fichero tiene una línea rota: ``resume_websession``
    lanza ``LoadError`` y el login se aborta. Devuelve la ruta nueva si lo ha apartado.
    """
    if not path.exists() or cookie_file_ok(path):
        return None
    target = path.with_name(path.name + ".corrupt")
    target.unlink(missing_ok=True)
    path.rename(target)
    return target


def make_api(phone: str, pin: str, cookies_file: Path, locale: str = "es"):
    """``TradeRepublicApi`` de pytr con login v2, cookies propias y tiempos de espera.

    pytr guarda en atributos *de clase* las suscripciones, las respuestas previas
    del websocket, el contador y el lock: se sustituyen por unos propios de la
    instancia para que dos sesiones (la app y el agente) no se mezclen.
    """
    from pytr.api import TradeRepublicApi

    api = TradeRepublicApi(phone_no=phone, pin=pin, locale=locale, save_cookies=True,
                           cookies_file=str(cookies_file), use_v2_login=True)
    logs.quiet_pytr(api.log)  # pytr escribe en la consola con colores; mejor al fichero de log
    api.subscriptions = {}
    api._previous_responses = {}
    api._subscription_id_counter = 1
    api._lock = asyncio.Lock()
    api._ws = None
    api._process_id = None
    api._required_action = None
    session = _TimeoutSession()
    session.headers = CaseInsensitiveDict(api._default_headers)
    session.cookies = api._websession.cookies
    api._websession = session
    return api


class TRSession:
    def __init__(self, credentials: Credentials | None = None, cookies_file: Path | None = None,
                 locale: str = "es", api_factory: Callable = make_api, pytr_dir: Path | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self._credentials = credentials
        self.cookies_file = Path(cookies_file or config.COOKIES_FILE)
        self.locale = locale
        self._api_factory = api_factory
        self._pytr_dir = Path(pytr_dir or PYTR_DIR)
        self._sleep = sleep
        self._api = None
        self._challenge: LoginChallenge | None = None
        self.notices: list[str] = []  # avisos para mostrar al usuario (p. ej. sesión dañada)

    # --- Credenciales y api ---------------------------------------------------

    @property
    def credentials(self) -> Credentials | None:
        if self._credentials is None:
            self._credentials = creds_store.load()
        return self._credentials

    @property
    def has_credentials(self) -> bool:
        return self.credentials is not None

    @property
    def api(self):
        """La ``TradeRepublicApi`` de pytr (para descargar datos tras ``resume`` o el login)."""
        if self._api is None:
            c = self.credentials
            if c is None:
                raise LoginRequired("No hay teléfono ni PIN guardados.")
            self.cookies_file.parent.mkdir(parents=True, exist_ok=True)
            self._api = self._api_factory(c.phone, c.pin, self.cookies_file, self.locale)
        return self._api

    def _adopt_pytr_cookies(self) -> None:
        """Si aún no hay sesión propia, reutiliza (copiándola) la que dejó ``pytr login``."""
        c = self.credentials
        if self.cookies_file.exists() or c is None:
            return
        legacy = self._pytr_dir / f"cookies.{c.phone}.txt"
        if legacy.is_file() and cookie_file_ok(legacy):
            self.cookies_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(legacy, self.cookies_file)

    # --- Sesión ---------------------------------------------------------------

    def resume(self) -> bool:
        """Reutiliza la sesión guardada. False si no hay o ha caducado (hay que hacer login).

        Lanza ``ConnectionProblem`` si no se puede contactar con Trade Republic,
        para no confundir "sin red" con "sesión caducada".
        """
        if not self.has_credentials:
            return False
        self._adopt_pytr_cookies()
        if repair_cookie_file(self.cookies_file) is not None:
            self.notices.append("La sesión guardada estaba dañada; hay que volver a iniciar sesión.")
            self._api = None
        try:
            ok = bool(self.api.resume_websession())
        except LoadError:
            return False
        except requests.RequestException as e:
            raise ConnectionProblem(f"No se puede conectar con Trade Republic: {e}") from e
        if ok:
            self.save()
        return ok

    def save(self) -> None:
        """Guarda las cookies de la sesión (se renuevan con el uso)."""
        if self._api is not None:
            try:
                self._api.save_websession()
            except OSError:
                pass

    def start_login(self) -> LoginChallenge:
        """Inicia un login nuevo. Trade Republic envía una notificación al móvil."""
        try:
            countdown = self.api.initiate_weblogin()
        except ValueError as e:
            raise LoginError(str(e)) from e
        except requests.HTTPError as e:
            code = e.response.status_code if e.response is not None else None
            if code in (400, 401, 403):
                raise CredentialsRejected("Trade Republic no acepta el teléfono o el PIN.") from e
            raise ConnectionProblem(f"No se puede conectar con Trade Republic: {e}") from e
        except requests.RequestException as e:
            raise ConnectionProblem(f"No se puede conectar con Trade Republic: {e}") from e
        self._challenge = LoginChallenge(needs_code=bool(self.api.weblogin_needs_authenticator),
                                         expires_at=time.time() + float(countdown))
        return self._challenge

    def _process(self) -> dict:
        try:
            return self.api._get_weblogin_process()
        except ValueError as e:
            if "expired" in str(e).lower():
                raise LoginExpired(str(e)) from e
            raise LoginError(str(e)) from e
        except requests.RequestException as e:
            raise ConnectionProblem(f"No se puede conectar con Trade Republic: {e}") from e

    def wait_for_confirmation(self, timeout: float | None = None,
                              poll_cb: Callable[[float], bool | None] | None = None,
                              interval: float = 2.0) -> None:
        """Espera a que el login se confirme en la app del móvil.

        ``poll_cb(segundos_restantes)`` se llama en cada comprobación; si devuelve
        ``False`` se cancela (``LoginCancelled``). Lanza ``LoginError`` si se
        rechaza y ``TimeoutError`` si caduca.
        """
        if self._challenge is None:
            raise LoginError("Primero hay que iniciar el login.")
        if self._challenge.needs_code:
            raise LoginError("Este login necesita el código de la app de autenticación.")
        deadline = self._challenge.expires_at
        if timeout is not None:
            deadline = min(deadline, time.time() + timeout)
        process = self._process()
        while True:
            status = process.get("status")
            if status in ("CONFIRMED", "COMPLETED"):
                self.save()
                self._challenge = None
                return
            if status in _EXPIRED_STATUSES:
                raise LoginExpired(f"La petición de acceso ha caducado ({status}).")
            if status != "PENDING":
                raise LoginError(f"Trade Republic ha rechazado el login ({status}).")
            remaining = deadline - time.time()
            if remaining <= 0:
                raise TimeoutError("No se ha confirmado el acceso a tiempo.")
            if poll_cb is not None and poll_cb(remaining) is False:
                raise LoginCancelled("Login cancelado.")
            self._sleep(min(interval, remaining))
            process = self._process()

    def submit_code(self, code: str) -> None:
        """Completa el login con el código de la app de autenticación."""
        if self._challenge is None:
            raise LoginError("Primero hay que iniciar el login.")
        try:
            self.api.complete_weblogin((code or "").strip())
        except ValueError as e:
            raise LoginError(str(e)) from e
        except requests.RequestException as e:
            raise ConnectionProblem(f"No se puede conectar con Trade Republic: {e}") from e
        self._challenge = None

    def logout(self, forget_credentials: bool = True) -> None:
        """Borra la sesión guardada y, si se pide, el teléfono y el PIN."""
        self.close()
        self._api = None
        self._challenge = None
        self.cookies_file.unlink(missing_ok=True)
        if forget_credentials:
            creds_store.clear()
            self._credentials = None

    def close(self) -> None:
        """Cierra el websocket si estaba abierto."""
        api = self._api
        if api is not None and getattr(api, "_ws", None) is not None:
            try:
                asyncio.run(api.close())
            except Exception:  # noqa: BLE001 - cerrar nunca debe fallar
                api._ws = None
