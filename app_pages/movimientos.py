"""Movimientos: buscador, lista agrupada por día y edición de categorías."""

import streamlit as st

from finanzas import db
from finanzas.ui import components as ui
from finanzas.ui import data, editing, fmt, status

MAX_ROWS = 300

d = data.load_or_stop("Movimientos")
month = ui.page_header("Movimientos", d.months)
cat_names = d.cats["name"].tolist()

with st.container(horizontal=True, vertical_alignment="center", key="tx_filters"):
    q = st.text_input("Buscar", placeholder="Buscar comercio o concepto", key="tx_q",
                      label_visibility="collapsed", width="stretch")
    sel_cats = st.multiselect("Categorías", cat_names, placeholder="Todas las categorías", key="tx_cats",
                              label_visibility="collapsed", width=260)
    scope = st.segmented_control("Periodo", ["mes", "todo"], default="mes", required=True, key="tx_scope",
                                 format_func=lambda s: fmt.month_name(month).capitalize() if s == "mes" else "Todo",
                                 label_visibility="collapsed")

view = d.tx[d.tx["month"] == month] if scope == "mes" else d.tx
if q:
    view = view[view["title"].str.contains(q, case=False, na=False, regex=False)
                | view["subtitle"].str.contains(q, case=False, na=False, regex=False)]
if sel_cats:
    view = view[view["category"].isin(sel_cats)]

with st.container(horizontal=True, vertical_alignment="center", key="tx_bar"):
    st.html(f'<p class="tr-note tnum">{len(view)} movimientos · total {ui.esc(fmt.signed(view["amount"].sum()))}</p>')
    mode = st.segmented_control("Vista", ["Lista", "Editar categorías"], default="Lista", required=True,
                                key="tx_mode", label_visibility="collapsed")

if mode == "Lista":
    rows = []
    for day, group in list(view.head(MAX_ROWS).groupby(view.head(MAX_ROWS)["date"].dt.date, sort=False)):
        rows.append(ui.day_header(fmt.day_label(day, d.today)))
        rows += [ui.list_row(r["title"] or r["subtitle"] or "Movimiento", r["category"], fmt.signed(r["amount"]),
                             positive=True if r["amount"] > 0 else None) for _, r in group.iterrows()]
    ui.list_block(rows, empty="No hay movimientos con estos filtros." if (q or sel_cats)
                  else "Aún no hay movimientos este mes.")
    if len(view) > MAX_ROWS:
        ui.note(f"Se muestran los {MAX_ROWS} más recientes. Usa el buscador para encontrar el resto.")
else:
    ui.note("Cambia la categoría en la tabla y pulsa Guardar.")
    edit = view[["id", "date", "title", "subtitle", "amount", "category", "event_type", "merchant"]].copy()
    edited = st.data_editor(
        edit, hide_index=True, width="stretch", height=520,
        disabled=["id", "date", "title", "subtitle", "amount", "event_type", "merchant"],
        column_config={
            "id": None, "merchant": None,
            "date": st.column_config.DateColumn("Fecha", format="DD/MM/YYYY"),
            "title": "Comercio / concepto", "subtitle": "Detalle",
            "amount": st.column_config.NumberColumn("Importe", format="%.2f €"),
            "category": st.column_config.SelectboxColumn("Categoría", options=cat_names, required=True),
            "event_type": "Tipo TR",
        },
        key=f"tx_editor_{st.session_state.get('tx_editor_version', 0)}",
    )
    changed = edited[edited["category"] != edit["category"]]
    if st.button(f"Guardar {len(changed)} cambios", disabled=changed.empty, type="primary", key="tx_save"):
        with db.connect(d.path) as conn:
            for _, r in changed.iterrows():
                db.set_category(conn, r["id"], r["category"])
        offers = {r["merchant"]: r["category"] for _, r in changed.iterrows() if r["merchant"]}
        st.session_state["merchant_offers"] = list(offers.items())
        st.session_state["tx_editor_version"] = st.session_state.get("tx_editor_version", 0) + 1
        status.queue_toast(f"{len(changed)} cambios guardados.")
        st.rerun()

offers = st.session_state.get("merchant_offers") or []
if offers:
    with st.container(key="surface_offers"):
        st.html('<h2 class="tr-section">¿Siempre igual?</h2>')
        ui.note("Crea una regla para que los movimientos de ese comercio, pasados y futuros, "
                "vayan siempre a la misma categoría.")
        for i, (merchant, category) in enumerate(offers):
            with st.container(horizontal=True, vertical_alignment="center", key=f"offer_{i}"):
                st.html(f'<div class="tr-row-title">{ui.esc(merchant)}</div>'
                        f'<div class="tr-row-sub">{ui.esc(category)}</div>')
                if st.button(f"Aplicar siempre a {merchant}", key=f"offer_apply_{i}"):
                    with db.connect(d.path) as conn:
                        n = editing.apply_merchant_rule(conn, merchant, category)
                    st.session_state["merchant_offers"] = [o for o in offers if o[0] != merchant]
                    status.queue_toast(f"Regla creada: {merchant} → {category} ({n} movimientos).")
                    st.rerun()
        if st.button("Ahora no", type="tertiary", key="offer_dismiss"):
            st.session_state.pop("merchant_offers", None)
            st.rerun()
