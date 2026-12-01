"""Barra de estado de todas las páginas: cuándo se actualizó, sincronizar ahora y
avisos (error, hay que confirmar el acceso).

Un fragmento se re-ejecuta cada pocos segundos: muestra el avance de la
sincronización y, si la base de datos ha cambiado (p. ej. porque el agente de
la bandeja ha sincronizado), vuelve a pintar la página entera.
"""

from datetime import datetime
from pathlib import Path

import streamlit as st

from finanzas import config, db, jobs, service
from finanzas.lock import SyncLock

from . import components as ui
from . import data, fmt

REFRESH_SECONDS = 3.0
_TOAST = "_pending_toast"
_SEEN = "_sync_seen_seq"


# --- Estado de la cuenta ---------------------------------------------------

def account() -> dict:
    """Teléfono guardado (enmascarado) y si hay una sesión guardada."""
    from finanzas.tr import credentials

    creds = credentials.load()
    return {
        "has_credentials": creds is not None,
        "phone": credentials.mask_phone(creds.phone) if creds else None,
        "has_session": Path(config.COOKIES_FILE).exists(),
    }


def sync_info(db_path: Path | None = None) -> dict:
    """Última sincronización, última correcta y si alguien está sincronizando."""
    path = Path(db_path or config.DB_PATH)
    last = last_ok = None
    if path.exists():
        with db.connect(path) as conn:
            row = conn.execute("SELECT * FROM sync_log ORDER BY id DESC LIMIT 1").fetchone()
            last = dict(row) if row else None
            row = conn.execute("SELECT * FROM sync_log WHERE status = ? ORDER BY id DESC LIMIT 1",
                               (service.OK,)).fetchone()
            last_ok = dict(row) if row else None
    return {"last": last, "last_ok": last_ok, "running": SyncLock().is_locked()}


# --- Textos ------------------------------------------------------------------

def ago(iso: str | None, now: datetime | None = None) -> str:
    """'hace un momento', 'hace 5 min', 'hace 2 h', 'ayer a las 18:04', 'el 3 dic a las 9:15'."""
    if not iso:
        return "nunca"
    try:
        when = datetime.fromisoformat(iso)
    except ValueError:
        return iso
    now = now or datetime.now()
    seconds = (now - when).total_seconds()
    if seconds < 60:
        return "hace un momento"
    if seconds < 3600:
        return f"hace {int(seconds // 60)} min"
    if when.date() == now.date():
        return f"hace {int(seconds // 3600)} h"
    if (now.date() - when.date()).days == 1:
        return f"ayer a las {when:%H:%M}"
    return f"el {fmt.short_date(when.date())} a las {when.hour}:{when:%M}"


def result_text(result: service.SyncResult) -> str:
    """Resumen corto del resultado, para el aviso emergente."""
    if result.status == service.OK:
        parts = []
        if result.new:
            parts.append(f"{result.new} movimiento{'s' if result.new != 1 else ''} nuevo{'s' if result.new != 1 else ''}")
        if result.updated:
            parts.append(f"{result.updated} actualizado{'s' if result.updated != 1 else ''}")
        if result.removed:
            parts.append(f"{result.removed} anulado{'s' if result.removed != 1 else ''}")
        return "Sincronizado · " + (", ".join(parts) if parts else "no hay movimientos nuevos")
    if result.status == service.LOGIN_REQUIRED:
        return "Trade Republic necesita que confirmes el acceso."
    if result.status == service.BUSY:
        return "Ya hay una sincronización en curso."
    return f"No se pudo sincronizar: {result.message}" if result.message else "No se pudo sincronizar."


def describe(info: dict, job: dict, now: datetime | None = None) -> dict:
    """Qué mostrar en la barra: texto, tono ('neg' o None) y acción ('login' o None)."""
    last, last_ok = info.get("last"), info.get("last_ok")
    if job.get("running") or info.get("running"):
        message = (job.get("message") if job.get("running") else "") or "Sincronizando…"
        return {"text": message, "tone": None, "action": None, "busy": True}
    updated = f"Actualizado {ago(last_ok['finished_at'], now)}" if last_ok else "Aún no se ha sincronizado"
    if last and last["status"] == service.LOGIN_REQUIRED:
        return {"text": "Hay que confirmar el acceso a Trade Republic", "tone": "neg",
                "action": "login", "busy": False, "sub": updated}
    if last and last["status"] == service.ERROR:
        return {"text": "No se pudo sincronizar", "tone": "neg", "action": None, "busy": False,
                "sub": updated, "detail": last.get("message") or ""}
    return {"text": updated, "tone": None, "action": None, "busy": False}


# --- Interfaz ------------------------------------------------------------------

def show_pending_toast() -> None:
    toast = st.session_state.pop(_TOAST, None)
    if toast:
        st.toast(toast)


def queue_toast(text: str) -> None:
    st.session_state[_TOAST] = text


def open_login() -> None:
    st.session_state["show_login"] = True


def _bar() -> None:
    snap = jobs.SYNC.snapshot()
    seen = st.session_state.setdefault(_SEEN, snap["seq"] if not snap["running"] else snap["seq"])
    if snap["seq"] > seen and snap["result"] is not None:
        st.session_state[_SEEN] = snap["seq"]
        queue_toast(result_text(snap["result"]))
        st.rerun()
    if data.changed_since_load():
        st.rerun()

    view = describe(sync_info(), snap)
    tone = {"neg": " tr-neg"}.get(view.get("tone") or "", "")
    sub = f'<span class="tr-status-sub"> · {ui.esc(view["sub"])}</span>' if view.get("sub") else ""
    dot = '<span class="tr-status-dot tr-status-busy"></span>' if view["busy"] else ""
    with st.container(horizontal=True, vertical_alignment="center", key="status_bar", gap="small"):
        st.html(f'<div class="tr-status" role="status" title="{ui.esc(view.get("detail", ""))}">'
                f'{dot}<span class="tr-status-text{tone}">{ui.esc(view["text"])}</span>{sub}</div>')
        if view["action"] == "login":
            if st.button("Confirmar acceso", key="status_login", type="tertiary"):
                open_login()
                st.rerun()
        if st.button("Sincronizar ahora", key="status_sync", type="tertiary", disabled=view["busy"]):
            jobs.SYNC.start()
            st.rerun(scope="fragment")


def render() -> None:
    """Pinta la barra de estado (llamar en cada página, antes del contenido)."""
    show_pending_toast()
    if data.using_demo():
        with st.container(horizontal=True, vertical_alignment="center", key="status_bar", gap="small"):
            st.html('<div class="tr-status" role="status"><span class="tr-status-text">'
                    'Estás viendo datos de ejemplo</span></div>')
            if st.button("Conectar mi cuenta", key="status_connect", type="tertiary"):
                st.session_state["use_demo"] = False
                open_login()
                st.rerun()
        return
    st.fragment(run_every=REFRESH_SECONDS)(_bar)()
