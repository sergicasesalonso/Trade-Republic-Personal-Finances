"""Carga de datos compartida por todas las páginas.

La lectura de la base se guarda en caché (``st.cache_data``) con una clave que
cambia en cuanto cambia el fichero: su fecha de modificación, si se usan los
datos de ejemplo y el día de hoy. Cuando el agente sincroniza en segundo plano,
la fecha cambia y la siguiente ejecución vuelve a leer.
"""

import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st

from finanzas import budget, config, db

MTIME_KEY = "_db_mtime"


def demo_db() -> Path:
    return config.DATA_DIR / "demo" / "finanzas.db"


def init_state() -> None:
    """Valores de sesión compartidos (antes de pintar cualquier página)."""
    st.session_state.setdefault("use_demo", False)


def using_demo() -> bool:
    return bool(st.session_state.get("use_demo"))


def db_path() -> Path:
    return demo_db() if using_demo() else config.DB_PATH


def ensure_demo() -> Path:
    """Crea los datos de ejemplo si todavía no existen."""
    path = demo_db()
    if not path.exists():
        from finanzas.demo import build_demo

        build_demo()
    return path


def mtime_ns(path: Path) -> int:
    """Fecha de modificación del fichero (0 si no existe)."""
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return 0


def cache_key(path: Path, demo: bool, today: date | None = None) -> tuple[str, int, bool, str]:
    """Clave de la caché: cambia si cambia el fichero, el modo de ejemplo o el día."""
    return str(path), mtime_ns(path), bool(demo), (today or date.today()).isoformat()


@dataclass
class Data:
    path: Path
    tx: pd.DataFrame
    cats: pd.DataFrame
    rules: pd.DataFrame
    positions: pd.DataFrame
    snapshots: pd.DataFrame
    today: date
    current: str
    months: list[str]

    @property
    def spending_names(self) -> list[str]:
        return self.cats.loc[self.cats["kind"] == "gasto", "name"].tolist()


@dataclass
class Month:
    month: str
    tx: pd.DataFrame
    budgets: dict[str, float]
    plan: budget.DailyPlan


def read(path: Path, today: date) -> Data:
    """Lee la base de datos (sin caché)."""
    with db.connect(path) as conn:
        tx, cats, rules = db.transactions_df(conn), db.categories_df(conn), db.rules_df(conn)
        positions, snapshots = db.positions_df(conn), db.snapshots_df(conn)
    current = today.strftime("%Y-%m")
    months = sorted(tx["month"].unique(), reverse=True) if not tx.empty else []
    if current not in months:
        months = [current] + months
    return Data(path, tx, cats, rules, positions, snapshots, today, current, months)


@st.cache_data(show_spinner=False, max_entries=8)
def _cached(path: str, mtime: int, demo: bool, today: str) -> Data:
    return read(Path(path), date.fromisoformat(today))


def load() -> Data | None:
    """Lee la base de datos activa. None si todavía no existe."""
    path = db_path()
    key = cache_key(path, using_demo())
    st.session_state[MTIME_KEY] = key[1]
    if not key[1]:
        return None
    return _cached(*key)


def changed_since_load() -> bool:
    """True si la base ha cambiado desde la última vez que se leyó en esta sesión."""
    seen = st.session_state.get(MTIME_KEY)
    return seen is not None and mtime_ns(db_path()) != seen


def load_or_stop(title: str) -> Data:
    """Como ``load`` pero, si no hay datos, lo explica y para la página."""
    from . import components as ui

    d = load()
    if d is not None and not d.tx.empty:
        return d
    ui.page_header(title)
    if ui.empty_state("Aún no hay movimientos. Se descargarán en la próxima sincronización con "
                      "Trade Republic, o puedes ver la app con datos de ejemplo.",
                      button="Ver con datos de ejemplo", key="go_demo"):
        ensure_demo()
        st.session_state["use_demo"] = True
        st.rerun()
    st.stop()


def for_month(d: Data, month: str) -> Month:
    with db.connect(d.path) as conn:
        budgets = db.budgets_for_month(conn, month)
    return Month(month, d.tx[d.tx["month"] == month], budgets, budget.daily_plan(d.tx, budgets, month, d.today))


def prev_month(month: str) -> str:
    return (pd.Period(month) - 1).strftime("%Y-%m")
