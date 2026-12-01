"""Ajustes: cuenta de Trade Republic, sincronización automática, avisos, datos,
categorías y reglas."""

import streamlit as st

from finanzas import config, db, prefs, service
from finanzas.agent import autostart
from finanzas.categories import FALLBACK_NEGATIVE, KINDS
from finanzas.ui import components as ui
from finanzas.ui import data, editing, status

ui.page_header("Ajustes")

# --- Cuenta ---------------------------------------------------------------------

ui.section("Cuenta de Trade Republic")
acct = status.account()
info = status.sync_info()
last, last_ok = info["last"], info["last_ok"]
if not acct["has_credentials"]:
    state, tone = "Sin conectar", None
elif not acct["has_session"]:
    state, tone = "Sin sesión", None
elif last and last["status"] == service.LOGIN_REQUIRED:
    state, tone = "Hay que confirmar el acceso", False
else:
    state, tone = "Conectada", True
ui.list_block([ui.list_row(acct["phone"] or "Ninguna cuenta conectada",
                           f"Última sincronización correcta: {status.ago(last_ok['finished_at'])}" if last_ok
                           else "Todavía no se ha sincronizado", state, avatar_text="TR", positive=tone)])

with st.container(horizontal=True, key="account_actions", gap="small"):
    if state != "Conectada":
        if st.button("Conectar" if not acct["has_credentials"] else "Confirmar acceso", type="primary"):
            status.open_login()
            st.session_state["use_demo"] = False
            st.rerun()
    if acct["has_session"] and st.button("Cerrar sesión", help="Borra la sesión guardada. El teléfono y el PIN "
                                                                 "se recuerdan para volver a conectar."):
        from finanzas.tr.session import TRSession

        TRSession().logout(forget_credentials=False)
        st.session_state.pop("skip_onboarding", None)
        status.queue_toast("Sesión cerrada.")
        st.rerun()
    if acct["has_credentials"] and st.button("Olvidar credenciales", type="tertiary", key="forget_ask"):
        st.session_state["confirm_forget"] = True
if st.session_state.get("confirm_forget"):
    with st.container(key="surface_forget"):
        ui.note("Se borrarán de este PC el teléfono, el PIN y la sesión. Tus movimientos se quedan.")
        with st.container(horizontal=True, gap="small"):
            if st.button("Olvidar", type="primary", key="forget_yes"):
                from finanzas.tr.session import TRSession

                TRSession().logout(forget_credentials=True)
                st.session_state.pop("confirm_forget", None)
                status.queue_toast("Teléfono y PIN olvidados.")
                st.rerun()
            if st.button("Cancelar", type="tertiary", key="forget_no"):
                st.session_state.pop("confirm_forget", None)
                st.rerun()

# --- Sincronización ---------------------------------------------------------------

ui.section("Sincronización automática")
ui.note("Mientras Finanzas está en la bandeja del sistema, se sincroniza solo: al encender el PC, al volver "
        "de la suspensión y cada pocas horas. Si Trade Republic pide confirmar el acceso, te avisará.")
current = prefs.all_prefs()


def _save(key: str, widget: str):
    def run():
        prefs.put(key, st.session_state[widget])
    return run


with st.container(horizontal=True, vertical_alignment="bottom", key="sync_prefs"):
    hours = int(current[prefs.SYNC_INTERVAL_HOURS]) if current[prefs.SYNC_INTERVAL_HOURS] in prefs.INTERVAL_CHOICES \
        else prefs.DEFAULTS[prefs.SYNC_INTERVAL_HOURS]
    st.selectbox("Sincronizar", prefs.INTERVAL_CHOICES, index=prefs.INTERVAL_CHOICES.index(hours),
                 format_func=lambda h: "Cada hora" if h == 1 else f"Cada {h} horas", key="pref_interval",
                 on_change=_save(prefs.SYNC_INTERVAL_HOURS, "pref_interval"), width=200)


def _toggle_autostart():
    on = st.session_state["pref_autostart"]
    try:
        autostart.set_enabled(on)
    except Exception as e:  # noqa: BLE001 - se muestra al usuario
        status.queue_toast(f"No se ha podido cambiar el inicio con Windows: {e}")


can_autostart = autostart.startup_dir() is not None
st.toggle("Iniciar con Windows", value=autostart.is_enabled(), key="pref_autostart",
          disabled=not can_autostart, on_change=_toggle_autostart,
          help="Abre Finanzas en la bandeja del sistema al iniciar sesión en Windows."
          if can_autostart else "Solo disponible en Windows.")

ui.section("Avisos")
st.toggle("Aviso diario con lo que puedes gastar hoy", value=bool(current[prefs.DAILY_NOTIFY]),
          key="pref_daily", on_change=_save(prefs.DAILY_NOTIFY, "pref_daily"))
if current[prefs.DAILY_NOTIFY]:
    hour = int(current[prefs.DAILY_NOTIFY_HOUR]) % 24
    st.selectbox("Hora del aviso", list(range(24)), index=hour, format_func=lambda h: f"{h}:00",
                 key="pref_hour", on_change=_save(prefs.DAILY_NOTIFY_HOUR, "pref_hour"), width=200)
st.toggle("Avisar al llegar al 80 % y al 100 % del presupuesto del mes", value=bool(current[prefs.BUDGET_ALERTS]),
          key="pref_alerts", on_change=_save(prefs.BUDGET_ALERTS, "pref_alerts"))

ui.section("Historial de sincronizaciones")
STATUS_TEXT = {service.OK: "Correcta", service.ERROR: "Error", service.LOGIN_REQUIRED: "Había que confirmar el acceso"}
log = None
if config.DB_PATH.exists():
    with db.connect(config.DB_PATH) as conn:
        log = db.sync_log_df(conn, 20)
if log is None or log.empty:
    ui.empty_state("Todavía no se ha sincronizado nunca.")
else:
    rows = []
    for r in log.itertuples(index=False):
        ok = r.status == service.OK
        if ok:
            detail = f"{r.new} nuevos, {r.updated} actualizados"
        elif r.status == service.LOGIN_REQUIRED:
            detail = "Trade Republic pidió confirmar el acceso"
        else:
            detail = r.message or "Error desconocido"
        rows.append(ui.list_row(STATUS_TEXT.get(r.status, r.status), f"{status.ago(r.finished_at or r.started_at)} · {detail}",
                                f"+{r.new}" if ok and r.new else "", avatar_text="✓" if ok else "!",
                                positive=None if ok else False))
    ui.list_block(rows)

# --- Datos --------------------------------------------------------------------------


def _toggle_demo():
    if st.session_state.get("use_demo"):
        data.ensure_demo()


ui.section("Datos")
st.toggle("Usar datos de ejemplo", key="use_demo", persist_state="session", on_change=_toggle_demo,
          help="Muestra la app con movimientos inventados. Tus datos no se tocan.")
d = data.load()
if d is None or d.tx.empty:
    ui.note("Todavía no hay movimientos en esta base de datos.")
else:
    ui.note(f"{len(d.tx)} movimientos · último: {d.tx['date'].max():%d/%m/%Y}"
            + (f" · cartera actualizada: {d.snapshots['taken_at'].max():%d/%m/%Y %H:%M}"
               if not d.snapshots.empty else ""))
ui.note(f"Tus datos se guardan en {config.DATA_DIR}")
if d is None:
    st.stop()

# --- Categorías -------------------------------------------------------------------

ui.section("Categorías")
ui.note("El tipo decide cómo cuenta: gasto, ingreso, inversión o excluido (no cuenta, p. ej. traspasos "
        "entre tus cuentas). Fijo = gasto que se reserva a principio de mes y no reduce tu gasto diario. "
        "Para borrar una categoría, selecciona su fila y pulsa la papelera.")
editor_key = f"cat_editor_{st.session_state.get('cat_editor_version', 0)}"
st.data_editor(
    d.cats, hide_index=True, width="stretch", num_rows="dynamic", key=editor_key,
    column_config={
        "name": st.column_config.TextColumn("Categoría", required=True),
        "kind": st.column_config.SelectboxColumn("Tipo", options=KINDS, required=True, default="gasto"),
        "fixed": st.column_config.CheckboxColumn("Fijo", default=False, help="Gasto fijo (solo gastos)."),
        "baseline": st.column_config.CheckboxColumn(
            "Cuenta como ingreso habitual", default=False,
            help="Nómina, intereses…: sirve para prever los ingresos del mes. Solo para ingresos."),
    },
)
changes = st.session_state.get(editor_key) or {}
deleted = editing.deleted_names(d.cats, changes)
reassign = None
if deleted:
    options = [n for n in d.cats["name"] if n not in deleted]
    names = ", ".join(f"«{n}»" for n in deleted)
    reassign = st.selectbox(f"Los movimientos, reglas y objetivos de {names} pasarán a", options,
                            index=options.index(FALLBACK_NEGATIVE) if FALLBACK_NEGATIVE in options else 0,
                            key="cat_reassign")
pending = any(changes.get(k) for k in ("edited_rows", "added_rows", "deleted_rows"))
if st.button("Guardar categorías", type="primary", disabled=not pending):
    try:
        with db.connect(d.path) as conn:
            out = editing.apply_category_changes(conn, d.cats, changes, reassign)
    except ValueError as e:
        st.html(f'<p class="tr-note tr-neg">{ui.esc(e)}</p>')
    else:
        st.session_state["cat_editor_version"] = st.session_state.get("cat_editor_version", 0) + 1
        msg = "Categorías guardadas."
        if out["deleted"]:
            msg += f" {out['deleted']} borrada{'s' if out['deleted'] != 1 else ''}; {out['moved']} movimientos movidos."
        status.queue_toast(msg)
        st.rerun()

# --- Reglas ---------------------------------------------------------------------------

ui.section("Reglas automáticas")
ui.note("Si el comercio o concepto contiene el texto (o expresión regular), se asigna la categoría. "
        "Tienen prioridad sobre las reglas por defecto. Los cambios manuales nunca se sobrescriben.")
if d.rules.empty:
    ui.empty_state("Aún no tienes reglas propias.")
for _, r in d.rules.iterrows():
    with st.container(horizontal=True, vertical_alignment="center", key=f"rule_{r['id']}"):
        st.html(f'<div class="tr-rule-pattern">{ui.esc(r["pattern"])}</div>'
                f'<div class="tr-row-sub">{ui.esc(r["category"])}</div>')
        if st.button("Eliminar", key=f"del_{r['id']}", type="tertiary"):
            with db.connect(d.path) as conn:
                db.delete_rule(conn, int(r["id"]))
                db.recategorize_all(conn)
            st.rerun()

with st.container(key="surface_rule"):
    with st.form("new_rule", clear_on_submit=True, border=False):
        a, b = st.columns(2)
        pat = a.text_input("Texto o expresión regular", placeholder="p. ej. alquiler|comunidad")
        cat = b.selectbox("Categoría", d.cats["name"].tolist())
        if st.form_submit_button("Añadir regla", type="primary") and pat.strip():
            with db.connect(d.path) as conn:
                db.add_rule(conn, pat.strip(), cat)
                n = db.recategorize_all(conn)
            status.queue_toast(f"Regla añadida; {n} movimientos reclasificados.")
            st.rerun()
