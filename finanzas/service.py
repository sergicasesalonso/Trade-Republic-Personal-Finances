"""Sincronización con Trade Republic, para la línea de comandos, la app y el agente.

``run_sync`` reutiliza la sesión guardada, descarga los movimientos nuevos y la
cartera, los guarda en la base local, hace como mucho una foto del patrimonio
al día y deja constancia en ``sync_log``. Un cerrojo en la carpeta de datos
impide que dos procesos sincronicen a la vez.

Si la sesión ha caducado no inicia un login (que enviaría una notificación al
móvil) salvo que se pida con ``interactive=True``.
"""

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import requests

from . import config, db
from .importer import events_to_rows, skipped_status_ids
from .lock import SyncLock
from .tr import fetch
from .tr.session import ConnectionProblem, LoginChallenge, LoginError, TRSession

OK, ERROR, LOGIN_REQUIRED, BUSY = "ok", "error", "login_required", "busy"
LOGIN_TIMEOUT = 150.0  # segundos para confirmar el acceso en el móvil


@dataclass
class SyncResult:
    status: str               # ok | error | login_required | busy (otro proceso está sincronizando)
    new: int = 0
    updated: int = 0
    message: str = ""
    removed: int = 0          # borrados porque Trade Republic los ha anulado
    started_at: str = ""
    finished_at: str = ""
    positions: int | None = None   # posiciones de la cartera guardadas (None: no se descargó)
    cash: float | None = None

    @property
    def ok(self) -> bool:
        return self.status == OK


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _say(on_status: Callable[[str], None] | None, message: str) -> None:
    if on_status:
        on_status(message)


def _archive_events(events: list[dict], path: Path) -> None:
    """Añade los eventos descargados al archivo local (permite reimportar sin conexión)."""
    if not events:
        return
    stored: dict[str, dict] = {}
    if path.exists():
        try:
            stored = {str(e["id"]): e for e in json.loads(path.read_text(encoding="utf-8"))}
        except (ValueError, KeyError, TypeError, OSError):
            stored = {}
    for e in events:
        stored[str(e["id"])] = e
    ordered = sorted(stored.values(), key=lambda e: e.get("timestamp") or "", reverse=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(ordered, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


async def _download(api, known_ids: set[str], full: bool, on_status,
                    since=None) -> tuple[list[dict], fetch.Portfolio | None, str]:
    try:
        _say(on_status, "Descargando movimientos…")
        events = await fetch.fetch_timeline(
            api, known_ids, full=full, since=since,
            on_page=lambda page, n: _say(on_status, f"Descargando movimientos… (página {page}, {n} movimientos)"))
        _say(on_status, "Descargando cartera…")
        try:
            portfolio, portfolio_error = await fetch.fetch_portfolio(api), ""
        except (fetch.FetchError, requests.RequestException, ValueError) as e:
            portfolio, portfolio_error = None, str(e)
        return events, portfolio, portfolio_error
    finally:
        await fetch.close(api)


def _is_auth_error(error: BaseException) -> bool:
    if isinstance(error, requests.HTTPError) and error.response is not None:
        return error.response.status_code in (401, 403)
    text = str(error).upper()
    return "AUTHENTICATION" in text or "UNAUTHORIZED" in text


def _login(session: TRSession, on_status, on_login_required) -> None:
    """Login interactivo: notificación al móvil o código de la app de autenticación."""
    challenge: LoginChallenge = session.start_login()
    code = on_login_required(challenge) if on_login_required else None
    if challenge.needs_code:
        if not code:
            raise LoginError("Hace falta el código de la app de autenticación.")
        session.submit_code(code)
    else:
        _say(on_status, "Confirma el acceso en la app de Trade Republic")
        session.wait_for_confirmation(
            timeout=LOGIN_TIMEOUT,
            poll_cb=lambda remaining: _say(on_status, f"Esperando confirmación… ({int(remaining)} s)"))


def run_sync(full: bool = False, on_status: Callable[[str], None] | None = None,
             on_login_required: Callable[[LoginChallenge | None], str | None] | None = None,
             interactive: bool = False, *, session: TRSession | None = None, db_path: Path | None = None,
             lock_path: Path | None = None, events_file: Path | None = None) -> SyncResult:
    """Sincroniza con Trade Republic. Nunca lanza excepciones: el resultado dice qué ha pasado.

    - ``on_status(mensaje)``: avance, para mostrarlo en la interfaz.
    - ``on_login_required(challenge)``: se llama con ``None`` si hace falta iniciar
      sesión y no es interactivo; con ``interactive=True`` se inicia el login y se
      llama con el ``LoginChallenge`` (si ``needs_code``, debe devolver el código).
    """
    lock = SyncLock(lock_path)
    if not lock.acquire():
        return SyncResult(BUSY, message="Ya hay una sincronización en curso.")
    started = _now()
    result = SyncResult(ERROR, started_at=started)
    try:
        session = session or TRSession()
        result = _sync(session, full, on_status, on_login_required, interactive, db_path, events_file, started)
    except Exception as e:  # noqa: BLE001 - el resultado se registra y se devuelve
        status = LOGIN_REQUIRED if _is_auth_error(e) else ERROR
        result = SyncResult(status, message=str(e) or type(e).__name__, started_at=started)
    finally:
        result.finished_at = result.finished_at or _now()
        try:
            with db.connect(db_path) as conn:
                db.log_sync(conn, result.started_at, result.finished_at, result.status,
                            result.new, result.updated, result.message or None)
        except Exception:  # noqa: BLE001 - no poder escribir el registro no debe tapar el resultado
            pass
        finally:
            lock.release()
    _say(on_status, result.message)
    return result


def _sync(session: TRSession, full, on_status, on_login_required, interactive, db_path, events_file,
          started) -> SyncResult:
    _say(on_status, "Conectando con Trade Republic…")
    try:
        resumed = session.resume()
    except ConnectionProblem as e:
        return SyncResult(ERROR, message=str(e), started_at=started)

    if not resumed:
        if not interactive or not session.has_credentials:
            if on_login_required:
                on_login_required(None)
            hint = "" if session.has_credentials else " (no hay teléfono ni PIN guardados)"
            return SyncResult(LOGIN_REQUIRED, started_at=started,
                              message=f"Hay que iniciar sesión en Trade Republic{hint}: ejecuta «finanzas login».")
        try:
            _login(session, on_status, on_login_required)
        except (LoginError, TimeoutError) as e:
            return SyncResult(LOGIN_REQUIRED, message=str(e), started_at=started)

    with db.connect(db_path) as conn:
        known = db.known_ids(conn)
        since = fetch.recheck_since(db.newest_timestamp(conn))
        # La primera sincronización de este motor lo descarga todo, para completar los
        # movimientos que se importaron antes (p. ej. con la pista de categoría del icono).
        first = conn.execute("SELECT 1 FROM sync_log WHERE status = ? LIMIT 1", (OK,)).fetchone() is None
    full = full or first
    events, portfolio, portfolio_error = asyncio.run(_download(session.api, known, full, on_status, since))
    session.save()
    _archive_events(events, Path(events_file or config.EVENTS_FILE))

    _say(on_status, "Guardando…")
    result = SyncResult(OK, started_at=started)
    with db.connect(db_path) as conn:
        # Los conocidos se actualizan (un pago pendiente que se liquida por otro importe)
        # y los que Trade Republic ha anulado se borran.
        result.new, result.updated = db.upsert_transactions(conn, events_to_rows(events))
        result.removed = db.delete_transactions(conn, skipped_status_ids(events))
        if portfolio is not None:
            db.save_portfolio(conn, portfolio.positions, portfolio.cash, _now())
            result.positions, result.cash = len(portfolio.positions), portfolio.cash
    parts = [f"{result.new} movimientos nuevos", f"{result.updated} actualizados"]
    if result.removed:
        parts.append(f"{result.removed} anulados")
    if portfolio is not None:
        parts.append(f"cartera: {result.positions} posiciones")
        if portfolio.missing_prices:
            parts.append(f"sin precio: {', '.join(portfolio.missing_prices)}")
    else:
        parts.append(f"no se pudo descargar la cartera ({portfolio_error})")
    result.message = "Sincronizado: " + ", ".join(parts) + "."
    return result


# --- Estado, para la interfaz ----------------------------------------------

def last_sync(db_path: Path | None = None, status: str | None = None) -> dict | None:
    """Última sincronización registrada (o la última con ese ``status``)."""
    path = Path(db_path or config.DB_PATH)
    if not path.exists():
        return None
    with db.connect(path) as conn:
        sql = "SELECT * FROM sync_log" + (" WHERE status = ?" if status else "") + " ORDER BY id DESC LIMIT 1"
        row = conn.execute(sql, (status,) if status else ()).fetchone()
    return dict(row) if row else None


def sync_status(db_path: Path | None = None, lock_path: Path | None = None,
                cookies_file: Path | None = None) -> dict:
    """Resumen para la interfaz: si se está sincronizando, la última vez y si hay sesión."""
    from .tr import credentials

    return {
        "running": SyncLock(lock_path).is_locked(),
        "last": last_sync(db_path),
        "last_ok": last_sync(db_path, OK),
        "has_credentials": credentials.load() is not None,
        "has_session": Path(cookies_file or config.COOKIES_FILE).exists(),
    }
