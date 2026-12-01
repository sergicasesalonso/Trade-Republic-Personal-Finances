"""Cambios que se hacen desde las tablas editables (sin Streamlit, para poder probarlos).

``st.data_editor`` guarda en la sesión qué filas se han editado, añadido o
borrado (``edited_rows``, ``added_rows``, ``deleted_rows``). Aquí se convierten
en cambios de la base de datos.
"""

import re

import pandas as pd

from finanzas import db


def _row(values: dict, base: dict | None = None) -> dict:
    out = dict(base or {})
    out.update(values)
    out["name"] = str(out.get("name") or "").strip()
    out["kind"] = out.get("kind") or "gasto"
    out["fixed"] = bool(out.get("fixed")) and out["kind"] == "gasto"
    out["baseline"] = bool(out.get("baseline")) and out["kind"] == "ingreso"
    return out


def deleted_names(original: pd.DataFrame, state: dict | None) -> list[str]:
    """Categorías que el usuario ha quitado de la tabla."""
    rows = (state or {}).get("deleted_rows") or []
    return [str(original.iloc[i]["name"]) for i in rows if 0 <= i < len(original)]


def apply_category_changes(conn, original: pd.DataFrame, state: dict | None,
                           reassign_to: str | None = None) -> dict:
    """Aplica las ediciones de la tabla de categorías.

    - Filas editadas: se guardan; si cambia el nombre, los movimientos pasan al nombre nuevo.
    - Filas añadidas: se crean.
    - Filas borradas: se borran con ``db.delete_category`` y sus movimientos,
      reglas y objetivos pasan a ``reassign_to``.

    Devuelve ``{"saved", "renamed", "deleted", "moved"}``.
    """
    state = state or {}
    out = {"saved": 0, "renamed": 0, "deleted": 0, "moved": 0}
    deletions = deleted_names(original, state)
    if deletions:
        if not reassign_to:
            raise ValueError("Elige a qué categoría pasan los movimientos de las categorías borradas.")
        if reassign_to in deletions:
            raise ValueError("La categoría de destino no puede ser una de las que se borran.")

    for i, changes in (state.get("edited_rows") or {}).items():
        i = int(i)
        if i >= len(original) or i in (state.get("deleted_rows") or []):
            continue
        old = original.iloc[i].to_dict()
        new = _row(changes, old)
        if not new["name"]:
            continue
        db.save_category(conn, new["name"], new["kind"], new["fixed"], new["baseline"])
        out["saved"] += 1
        if new["name"] != old["name"]:
            out["moved"] += db.delete_category(conn, old["name"], new["name"])
            out["renamed"] += 1

    for values in state.get("added_rows") or []:
        new = _row(values)
        if new["name"]:
            db.save_category(conn, new["name"], new["kind"], new["fixed"], new["baseline"])
            out["saved"] += 1

    for name in deletions:
        out["moved"] += db.delete_category(conn, name, reassign_to)
        out["deleted"] += 1
    return out


def merchant_pattern(merchant: str) -> str:
    """Expresión regular que encuentra el comercio en el concepto original
    ('Bar Pepe' encaja con 'SUMUP *BAR  PEPE SL')."""
    return r"\s+".join(re.escape(w) for w in merchant.split())


def apply_merchant_rule(conn, merchant: str, category: str) -> int:
    """Regla «siempre esta categoría para este comercio» y la aplica a todos sus movimientos.

    Devuelve cuántos movimientos de ese comercio quedan en la categoría.
    """
    merchant = (merchant or "").strip()
    if not merchant:
        raise ValueError("Este movimiento no tiene comercio.")
    pattern = merchant_pattern(merchant)
    conn.execute("DELETE FROM rules WHERE pattern = ?", (pattern,))
    db.add_rule(conn, pattern, category, first=True)  # la decisión más reciente manda
    conn.execute("UPDATE transactions SET category = ? WHERE merchant = ?", (category, merchant))
    db.recategorize_all(conn)
    return conn.execute("SELECT COUNT(*) FROM transactions WHERE merchant = ? AND category = ?",
                        (merchant, category)).fetchone()[0]
