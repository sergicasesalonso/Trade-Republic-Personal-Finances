"""Bienvenida y conexión con Trade Republic, sin terminal.

Se muestra en lugar del panel si no hay teléfono y PIN guardados o no hay
sesión, o cuando se pide confirmar el acceso. El login corre en un hilo
(``jobs.LoginFlow``) guardado en un registro del proceso; la sesión de
Streamlit solo guarda su id, así que las re-ejecuciones no lo pierden.
"""

import re

import streamlit as st

from finanzas import config, db, jobs, service

from . import components as ui
from . import data, status

FLOW_KEY = "login_flow_id"
SKIP_KEY = "skip_onboarding"
FEATURES = [
    ("Se actualiza solo", "Cada pocas horas descarga lo nuevo, sin que tengas que hacer nada."),
    ("Sabes cuánto puedes gastar hoy", "Según tu objetivo de ahorro y tus gastos fijos."),
    ("Tus datos no salen de este PC", "Nada se sube a ningún servidor."),
]


def needed(account: dict) -> bool:
    """True si hay que mostrar la bienvenida / conexión en vez del panel."""
    if st.query_params.get("conectar"):
        st.query_params.pop("conectar", None)
        st.session_state["show_login"] = True
        st.session_state["use_demo"] = False
    if st.session_state.get("show_login") or st.session_state.get(FLOW_KEY):
        return True
    if data.using_demo() or st.session_state.get(SKIP_KEY):
        return False
    return not (account["has_credentials"] and account["has_session"])


def normalize_phone(text: str) -> str:
    """'600 12 34 56' → '+34600123456'; '0049 151…' → '+49151…'."""
    digits = re.sub(r"[^\d+]", "", text or "")
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    if digits and not digits.startswith("+"):
        digits = "+34" + digits
    return digits


def validate(phone: str, pin: str) -> str | None:
    if not re.fullmatch(r"\+\d{8,15}", phone):
        return "Escribe el teléfono con el prefijo del país, p. ej. +34 600 123 456."
    if not re.fullmatch(r"\d{4}", pin or ""):
        return "El PIN de Trade Republic tiene 4 cifras."
    return None


def _local_data() -> int:
    """Movimientos ya guardados en este PC (para poder verlos sin conectar)."""
    if not config.DB_PATH.exists():
        return 0
    with db.connect(config.DB_PATH) as conn:
        return conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]


def _start(phone: str | None = None, pin: str | None = None) -> None:
    flow = jobs.LoginFlow(phone, pin)
    st.session_state[FLOW_KEY] = jobs.register(flow)
    flow.start()


def _finish(go_to_dashboard: bool = True) -> None:
    jobs.forget_flow(st.session_state.pop(FLOW_KEY, None))
    if go_to_dashboard:
        st.session_state.pop("show_login", None)
        st.session_state["use_demo"] = False


def _intro() -> None:
    st.html(
        '<div class="tr-onb-head">'
        '<img class="tr-onb-logo" src="/app/static/icon-256.png" alt="" width="48" height="48">'
        '<h1 class="tr-title">Finanzas</h1>'
        '<p class="tr-onb-lead">Tus movimientos y tu cartera de Trade Republic, siempre al día y en un solo vistazo.</p>'
        '</div>'
    )
    rows = "".join(
        f'<div class="tr-row"><div class="tr-avatar" aria-hidden="true">{n}</div><div class="tr-row-main">'
        f'<div class="tr-row-title">{ui.esc(title)}</div><div class="tr-onb-sub">{ui.esc(sub)}</div></div></div>'
        for n, (title, sub) in enumerate(FEATURES, start=1))
    st.html(f'<div class="tr-list tr-onb-features">{rows}</div>')


def _credentials_form(account: dict) -> None:
    use_saved = account["has_credentials"] and not st.session_state.get("onb_new_phone")
    with st.container(key="surface_login"):
        st.html('<h2 class="tr-section">Conecta tu cuenta</h2>')
        if use_saved:
            ui.note(f"Teléfono guardado: {account['phone']}. Trade Republic te pedirá que confirmes "
                    "el acceso en la app del móvil.")
            if st.button("Conectar", type="primary", key="onb_connect_saved", width="stretch"):
                _start()
                st.rerun()
            if st.button("Usar otro teléfono", type="tertiary", key="onb_other"):
                st.session_state["onb_new_phone"] = True
                st.rerun()
        else:
            with st.form("onb_form", border=False):
                phone = st.text_input("Teléfono", placeholder="+34 600 123 456", key="onb_phone")
                pin = st.text_input("PIN", type="password", max_chars=4, placeholder="4 cifras", key="onb_pin")
                send = st.form_submit_button("Conectar", type="primary", width="stretch")
            if send:
                phone = normalize_phone(phone)
                error = validate(phone, pin.strip())
                if error:
                    st.html(f'<p class="tr-note tr-neg">{ui.esc(error)}</p>')
                else:
                    _start(phone, pin.strip())
                    st.rerun()
        ui.note("El teléfono y el PIN se guardan en el Administrador de credenciales de Windows y solo se "
                "usan para conectar con Trade Republic. Tus movimientos se guardan únicamente en este PC.")


def _alternatives(account: dict) -> None:
    with st.container(horizontal=True, key="onb_alt", gap="small"):
        if st.session_state.get("show_login") and (account["has_credentials"] or _local_data()):
            if st.button("Volver al panel", type="tertiary", key="onb_back"):
                _finish()
                st.session_state[SKIP_KEY] = True
                st.rerun()
        elif _local_data():
            if st.button("Ver mis datos guardados", type="tertiary", key="onb_local"):
                st.session_state[SKIP_KEY] = True
                st.rerun()
        if st.button("Ver con datos de ejemplo", type="tertiary", key="onb_demo"):
            with st.spinner("Preparando los datos de ejemplo…"):
                data.ensure_demo()
            _finish()
            st.session_state["use_demo"] = True
            st.rerun()


def _countdown(remaining: float | None) -> str:
    if remaining is None:
        return ""
    s = int(remaining)
    return f"{s // 60}:{s % 60:02d}"


def _flow_view() -> None:
    flow = jobs.get_flow(st.session_state.get(FLOW_KEY))
    if flow is None:  # el servidor se reinició: se vuelve al formulario
        st.session_state.pop(FLOW_KEY, None)
        st.rerun()
    s = flow.snapshot()

    if s.state == jobs.DONE:
        result = s.result
        if result is not None and result.status in (service.OK, service.BUSY):
            status.queue_toast("Cuenta conectada · " + status.result_text(result))
            _finish()
            st.rerun()
        with st.container(key="surface_flow"):
            st.html('<h2 class="tr-section">Cuenta conectada</h2>')
            ui.note("La primera descarga no ha terminado bien: "
                    + (status.result_text(result) if result else "error desconocido")
                    + " Se volverá a intentar automáticamente.")
            if st.button("Ir al panel", type="primary", key="flow_go"):
                _finish()
                st.rerun()
        return

    if s.state in (jobs.FAILED, jobs.CANCELLED):
        with st.container(key="surface_flow"):
            st.html('<h2 class="tr-section">No se ha podido conectar</h2>' if s.state == jobs.FAILED
                    else '<h2 class="tr-section">Conexión cancelada</h2>')
            if s.error:
                st.html(f'<p class="tr-onb-error tr-neg">{ui.esc(s.error)}</p>')
            with st.container(horizontal=True, gap="small"):
                if st.button("Reintentar", type="primary", key="flow_retry"):
                    jobs.forget_flow(st.session_state.pop(FLOW_KEY, None))
                    _start()
                    st.rerun()
                if st.button("Cambiar teléfono o PIN", type="tertiary", key="flow_change"):
                    jobs.forget_flow(st.session_state.pop(FLOW_KEY, None))
                    st.session_state["onb_new_phone"] = True
                    st.rerun()
        return

    with st.container(key="surface_flow"):
        if s.state == jobs.WAITING:
            st.html('<h2 class="tr-section">Confirma el acceso</h2>'
                    '<p class="tr-onb-lead">Abre la app de Trade Republic en tu móvil y confirma el acceso.</p>')
            if s.remaining is not None:
                total = service.LOGIN_TIMEOUT
                ui.progress(s.remaining / total, left="La petición caduca en", right=_countdown(s.remaining))
        elif s.state in (jobs.NEED_CODE, jobs.CHECKING_CODE):
            st.html('<h2 class="tr-section">Código de verificación</h2>'
                    '<p class="tr-onb-lead">Escribe el código de 6 cifras de tu app de autenticación.</p>')
            with st.form("flow_code", border=False, clear_on_submit=True):
                code = st.text_input("Código", max_chars=6, placeholder="123456", key="flow_code_input")
                ok = st.form_submit_button("Confirmar", type="primary", disabled=s.state == jobs.CHECKING_CODE)
            if ok and code.strip():
                flow.submit_code(code)
            if s.error:
                st.html(f'<p class="tr-onb-error tr-neg">{ui.esc(s.error)}</p>')
            if s.remaining is not None:
                ui.note(f"Caduca en {_countdown(s.remaining)}")
        elif s.state == jobs.SYNCING:
            st.html('<h2 class="tr-section">Descargando tu historial</h2>'
                    f'<p class="tr-onb-lead">{ui.esc(s.message)}</p>')
            ui.note("La primera vez descarga todos tus movimientos y puede tardar un par de minutos.")
        else:
            st.html('<h2 class="tr-section">Conectando…</h2>'
                    f'<p class="tr-onb-lead">{ui.esc(s.message or "Conectando con Trade Republic…")}</p>')
        if s.notice:
            ui.note(s.notice)
        if s.state != jobs.SYNCING and st.button("Cancelar", type="tertiary", key="flow_cancel"):
            flow.cancel()
            jobs.forget_flow(st.session_state.pop(FLOW_KEY, None))
            st.rerun()


def render(account: dict) -> None:
    """Pinta la pantalla de bienvenida o el avance del login."""
    status.show_pending_toast()
    with st.container(key="onboarding"):
        _intro()
        if st.session_state.get(FLOW_KEY):
            st.fragment(run_every=1.0)(_flow_view)()
        else:
            _credentials_form(account)
        _alternatives(account)
