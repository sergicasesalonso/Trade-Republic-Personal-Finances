"""Base de datos SQLite local con movimientos, categorías, reglas y objetivos.

El esquema se versiona con ``PRAGMA user_version``: ``SCHEMA`` es la versión 0
(la de las primeras versiones del programa) y cada función de ``MIGRATIONS``
sube una versión. Al abrir la base se aplican las que falten, sin perder datos.
"""

import hashlib
import json
import sqlite3
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

import pandas as pd

from . import config
from .categories import BASELINE_INCOME, DEFAULT_CATEGORIES, DEFAULT_FIXED, categorize, normalize_merchant, spec

SCHEMA = """
CREATE TABLE IF NOT EXISTS transactions (
    id              TEXT PRIMARY KEY,
    timestamp       TEXT NOT NULL,
    date            TEXT NOT NULL,
    title           TEXT,
    subtitle        TEXT,
    event_type      TEXT,
    amount          REAL NOT NULL,
    currency        TEXT,
    category        TEXT NOT NULL,
    category_manual INTEGER NOT NULL DEFAULT 0,
    note            TEXT
);
CREATE INDEX IF NOT EXISTS idx_tx_date ON transactions(date);

CREATE TABLE IF NOT EXISTS categories (
    name TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('gasto','ingreso','inversion','excluido')),
    fixed INTEGER NOT NULL DEFAULT 0  -- gasto fijo (alquiler, facturas...)
);

CREATE TABLE IF NOT EXISTS rules (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    pattern  TEXT NOT NULL,
    category TEXT NOT NULL
);

-- Objetivos mensuales. month = 'YYYY-MM' o '*' (se aplica a todos los meses
-- que no tengan uno propio). category = nombre de categoría, '__TOTAL__'
-- (límite de gasto total) o '__AHORRO__' (objetivo de ahorro).
CREATE TABLE IF NOT EXISTS budgets (
    month    TEXT NOT NULL,
    category TEXT NOT NULL,
    amount   REAL NOT NULL,
    PRIMARY KEY (month, category)
);

CREATE TABLE IF NOT EXISTS snapshots (
    taken_at TEXT PRIMARY KEY,
    cash     REAL,
    invested REAL
);

CREATE TABLE IF NOT EXISTS positions (
    isin      TEXT PRIMARY KEY,
    name      TEXT,
    quantity  REAL,
    price     REAL,
    avg_cost  REAL,
    net_value REAL
);
"""

TOTAL = "__TOTAL__"
SAVINGS = "__AHORRO__"

# Clave de ``settings`` con las categorías borradas: {borrada: categoría a la que se movió}.
DELETED_CATEGORIES = "deleted_categories"
# Clave de ``settings`` con la huella de las reglas con las que se clasificó por última vez.
RULES_FINGERPRINT = "rules_fingerprint"


def rules_fingerprint() -> str:
    s = spec()
    keys = ("merchantRules", "eventTypes", "textFirstEventTypes", "iconHints", "fallback")
    payload = json.dumps({k: s[k] for k in keys}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


# --- Migraciones -----------------------------------------------------------

def _columns(conn, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _m1_sync_log_and_settings(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS sync_log (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            started_at  TEXT NOT NULL,
            finished_at TEXT,
            status      TEXT NOT NULL CHECK (status IN ('ok','error','login_required')),
            new         INTEGER NOT NULL DEFAULT 0,
            updated     INTEGER NOT NULL DEFAULT 0,
            message     TEXT
        )""")
    conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")


def _m2_category_baseline(conn) -> None:
    """``baseline``: ingreso recurrente (nómina, intereses) que cuenta para los ingresos previstos."""
    if "baseline" not in _columns(conn, "categories"):
        conn.execute("ALTER TABLE categories ADD COLUMN baseline INTEGER NOT NULL DEFAULT 0")
    conn.executemany("UPDATE categories SET baseline = 1 WHERE name = ?", [(n,) for n in BASELINE_INCOME])


def _m3_transaction_merchant(conn) -> None:
    """``merchant``: nombre del comercio normalizado, para agrupar y buscar."""
    if "merchant" not in _columns(conn, "transactions"):
        conn.execute("ALTER TABLE transactions ADD COLUMN merchant TEXT")
    rows = conn.execute("SELECT id, title FROM transactions").fetchall()
    conn.executemany("UPDATE transactions SET merchant = ? WHERE id = ?",
                     [(normalize_merchant(r[1]), r[0]) for r in rows])
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tx_merchant ON transactions(merchant)")


def _m4_transaction_category_hint(conn) -> None:
    """``category_hint``: pista de categoría del icono de Trade Republic (``groceries``...)."""
    if "category_hint" not in _columns(conn, "transactions"):
        conn.execute("ALTER TABLE transactions ADD COLUMN category_hint TEXT")


def _m5_rule_priority(conn) -> None:
    """``priority``: las reglas con más prioridad se miran antes (a igualdad, la más antigua)."""
    if "priority" not in _columns(conn, "rules"):
        conn.execute("ALTER TABLE rules ADD COLUMN priority INTEGER NOT NULL DEFAULT 0")


# MIGRATIONS[i] lleva la base de la versión i a la i + 1.
MIGRATIONS: list[Callable[[sqlite3.Connection], None]] = [
    _m1_sync_log_and_settings,
    _m2_category_baseline,
    _m3_transaction_merchant,
    _m4_transaction_category_hint,
    _m5_rule_priority,
]
SCHEMA_VERSION = len(MIGRATIONS)


def schema_version(conn) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def migrate(conn) -> int:
    """Aplica las migraciones pendientes, cada una en su propia transacción.

    ``BEGIN IMMEDIATE`` bloquea la base mientras tanto, así que si la app y el
    agente la abren a la vez, solo uno migra. Devuelve la versión final.
    """
    conn.commit()
    while schema_version(conn) < SCHEMA_VERSION:
        conn.execute("BEGIN IMMEDIATE")
        try:
            version = schema_version(conn)  # otro proceso pudo migrar mientras esperábamos
            if version < SCHEMA_VERSION:
                MIGRATIONS[version](conn)
                conn.execute(f"PRAGMA user_version = {version + 1}")
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    return schema_version(conn)


@contextmanager
def connect(path: Path | None = None):
    path = Path(path or config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
        migrate(conn)
        deleted = deleted_categories(conn)
        conn.executemany(
            "INSERT OR IGNORE INTO categories(name, kind, fixed, baseline) VALUES (?, ?, ?, ?)",
            [(n, k, int(n in DEFAULT_FIXED), int(n in BASELINE_INCOME))
             for n, k in DEFAULT_CATEGORIES.items() if n not in deleted],
        )
        _recategorize_if_rules_changed(conn)
        yield conn
        conn.commit()
    finally:
        conn.close()


# --- Ajustes ---------------------------------------------------------------

def get_setting(conn, key: str, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return default if row is None else json.loads(row[0])


def set_setting(conn, key: str, value) -> None:
    if value is None:
        conn.execute("DELETE FROM settings WHERE key = ?", (key,))
    else:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )


# --- Movimientos -----------------------------------------------------------

_RULES_ORDER = "ORDER BY priority DESC, id"  # gana la primera regla que encaja


def user_rules(conn) -> list[tuple[str, str]]:
    return [(r["pattern"], r["category"])
            for r in conn.execute(f"SELECT pattern, category FROM rules {_RULES_ORDER}")]


def _categorizer(conn) -> Callable[..., str]:
    """``categorize`` con las reglas del usuario y sin devolver categorías borradas."""
    rules = user_rules(conn)
    deleted = deleted_categories(conn)

    def run(title: str, event_type: str, amount: float, hint: str | None = None) -> str:
        category = categorize(title, event_type, amount, rules, hint)
        seen = set()
        while category in deleted and category not in seen:
            seen.add(category)
            category = deleted[category]
        return category

    return run


_COMPARED = ("timestamp", "date", "title", "subtitle", "event_type", "amount", "currency", "category", "merchant")


def upsert_transactions(conn, rows: list[dict]) -> tuple[int, int]:
    """Inserta o actualiza movimientos. Respeta las categorías puestas a mano.

    Devuelve (nuevos, actualizados); los que llegan sin cambios no cuentan.
    """
    categorize_row = _categorizer(conn)
    new = updated = 0
    for r in rows:
        existing = conn.execute("SELECT * FROM transactions WHERE id = ?", (r["id"],)).fetchone()
        if existing and existing["category_manual"]:
            category = existing["category"]
        else:
            hint = r.get("category_hint") or (existing["category_hint"] if existing else None)
            category = categorize_row(r["title"], r["event_type"], r["amount"], hint)
        values = {**r, "category": category, "merchant": normalize_merchant(r["title"]),
                  "category_hint": r.get("category_hint")}
        if existing and all(existing[k] == values[k] for k in _COMPARED if k in values) and (
                values["category_hint"] is None or existing["category_hint"] == values["category_hint"]):
            continue  # sin cambios
        conn.execute(
            """INSERT INTO transactions(id, timestamp, date, title, subtitle, event_type,
                                        amount, currency, category, merchant, category_hint)
               VALUES (:id, :timestamp, :date, :title, :subtitle, :event_type,
                       :amount, :currency, :category, :merchant, :category_hint)
               ON CONFLICT(id) DO UPDATE SET
                   timestamp=excluded.timestamp, date=excluded.date, title=excluded.title,
                   subtitle=excluded.subtitle, event_type=excluded.event_type,
                   amount=excluded.amount, currency=excluded.currency,
                   category=excluded.category, merchant=excluded.merchant,
                   category_hint=COALESCE(excluded.category_hint, transactions.category_hint)""",
            values,
        )
        if existing:
            updated += 1
        else:
            new += 1
        conn.execute("INSERT OR IGNORE INTO categories(name, kind) VALUES (?, 'gasto')", (category,))
    return new, updated


def _recategorize_if_rules_changed(conn) -> None:
    """Si han cambiado las reglas compartidas (categories.json), reclasifica lo no editado a mano."""
    current = rules_fingerprint()
    if get_setting(conn, RULES_FINGERPRINT) != current:
        recategorize_all(conn)
        set_setting(conn, RULES_FINGERPRINT, current)


def known_ids(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT id FROM transactions")}


def newest_timestamp(conn) -> str | None:
    """Fecha del movimiento guardado más reciente."""
    return conn.execute("SELECT MAX(timestamp) FROM transactions").fetchone()[0]


def delete_transactions(conn, ids) -> int:
    """Borra movimientos (p. ej. pagos que Trade Republic ha anulado). Devuelve cuántos."""
    ids = list(ids)
    removed = 0
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        marks = ",".join("?" * len(chunk))
        removed += conn.execute(f"DELETE FROM transactions WHERE id IN ({marks})", chunk).rowcount
    return removed


def recategorize_all(conn) -> int:
    """Vuelve a aplicar las reglas a todos los movimientos no editados a mano."""
    categorize_row = _categorizer(conn)
    rows = conn.execute(
        "SELECT id, title, event_type, amount, category_hint FROM transactions WHERE category_manual = 0"
    ).fetchall()
    for r in rows:
        cat = categorize_row(r["title"], r["event_type"], r["amount"], r["category_hint"])
        conn.execute("UPDATE transactions SET category = ? WHERE id = ?", (cat, r["id"]))
        conn.execute("INSERT OR IGNORE INTO categories(name, kind) VALUES (?, 'gasto')", (cat,))
    return len(rows)


def set_category(conn, tx_id: str, category: str) -> None:
    conn.execute(
        "UPDATE transactions SET category = ?, category_manual = 1 WHERE id = ?", (category, tx_id)
    )


def transactions_df(conn) -> pd.DataFrame:
    df = pd.read_sql_query(
        """SELECT t.*, COALESCE(c.kind, 'gasto') AS kind, COALESCE(c.fixed, 0) AS fixed,
                  COALESCE(c.baseline, 0) AS baseline
           FROM transactions t LEFT JOIN categories c ON c.name = t.category
           ORDER BY t.timestamp DESC""",
        conn,
    )
    df["date"] = pd.to_datetime(df["date"])
    df["month"] = df["date"].dt.strftime("%Y-%m")
    return df


# --- Categorías y reglas ---------------------------------------------------

def categories_df(conn) -> pd.DataFrame:
    df = pd.read_sql_query("SELECT name, kind, fixed, baseline FROM categories ORDER BY kind, name", conn)
    df["fixed"] = df["fixed"].astype(bool)
    df["baseline"] = df["baseline"].astype(bool)
    return df


def save_category(conn, name: str, kind: str, fixed: bool = False, baseline: bool | None = None) -> None:
    """Crea o actualiza una categoría. ``baseline=None`` conserva el valor que tuviera."""
    conn.execute(
        "INSERT INTO categories(name, kind, fixed, baseline) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(name) DO UPDATE SET kind=excluded.kind, fixed=excluded.fixed"
        + (", baseline=excluded.baseline" if baseline is not None else ""),
        (name, kind, int(bool(fixed)), int(bool(baseline))),
    )
    deleted = deleted_categories(conn)
    if deleted.pop(name, None) is not None:
        set_setting(conn, DELETED_CATEGORIES, deleted or None)


def deleted_categories(conn) -> dict[str, str]:
    return get_setting(conn, DELETED_CATEGORIES, {}) or {}


def delete_category(conn, name: str, reassign_to: str) -> int:
    """Borra una categoría y mueve sus movimientos, reglas y objetivos a ``reassign_to``.

    La categoría queda recordada como borrada, así que ni las reglas por defecto
    ni la próxima sincronización la vuelven a crear. Devuelve los movimientos movidos.
    """
    if name == reassign_to:
        raise ValueError("La categoría de destino tiene que ser otra.")
    exists = "SELECT 1 FROM categories WHERE name = ?"
    if conn.execute(exists, (name,)).fetchone() is None:
        raise ValueError(f"No existe la categoría «{name}».")
    if conn.execute(exists, (reassign_to,)).fetchone() is None:
        raise ValueError(f"No existe la categoría «{reassign_to}».")

    moved = conn.execute("UPDATE transactions SET category = ? WHERE category = ?", (reassign_to, name)).rowcount
    conn.execute("UPDATE rules SET category = ? WHERE category = ?", (reassign_to, name))
    conn.execute("UPDATE OR IGNORE budgets SET category = ? WHERE category = ?", (reassign_to, name))
    conn.execute("DELETE FROM budgets WHERE category = ?", (name,))
    conn.execute("DELETE FROM categories WHERE name = ?", (name,))

    deleted = {k: (reassign_to if v == name else v) for k, v in deleted_categories(conn).items()}
    deleted[name] = reassign_to
    deleted.pop(reassign_to, None)
    set_setting(conn, DELETED_CATEGORIES, deleted)
    return moved


def rules_df(conn) -> pd.DataFrame:
    return pd.read_sql_query(f"SELECT id, pattern, category FROM rules {_RULES_ORDER}", conn)


def add_rule(conn, pattern: str, category: str, first: bool = False) -> None:
    """Añade una regla al final; con ``first``, por delante de todas las que ya hay."""
    priority = 0
    if first:
        priority = conn.execute("SELECT COALESCE(MAX(priority), 0) + 1 FROM rules").fetchone()[0]
    conn.execute("INSERT INTO rules(pattern, category, priority) VALUES (?, ?, ?)", (pattern, category, priority))


def delete_rule(conn, rule_id: int) -> None:
    conn.execute("DELETE FROM rules WHERE id = ?", (rule_id,))


# --- Objetivos -------------------------------------------------------------

def budgets_for_month(conn, month: str) -> dict[str, float]:
    """Objetivos efectivos de un mes: los genéricos ('*') sobrescritos por los del mes."""
    out: dict[str, float] = {}
    for m in ("*", month):
        for r in conn.execute("SELECT category, amount FROM budgets WHERE month = ?", (m,)):
            out[r["category"]] = r["amount"]
    return out


def set_budget(conn, month: str, category: str, amount: float | None) -> None:
    if amount is None or amount <= 0:
        conn.execute("DELETE FROM budgets WHERE month = ? AND category = ?", (month, category))
    else:
        conn.execute(
            "INSERT INTO budgets(month, category, amount) VALUES (?, ?, ?) "
            "ON CONFLICT(month, category) DO UPDATE SET amount=excluded.amount",
            (month, category, amount),
        )


# --- Cartera ---------------------------------------------------------------

def save_portfolio(conn, positions: list[dict], cash: float | None, taken_at: str) -> None:
    """Guarda la cartera y la foto del patrimonio.

    Hay como mucho una foto por día (``taken_at`` en ISO, hora local): la nueva
    sustituye a las anteriores de la misma fecha.
    """
    conn.execute("DELETE FROM positions")
    conn.executemany(
        "INSERT INTO positions(isin, name, quantity, price, avg_cost, net_value) "
        "VALUES (:isin, :name, :quantity, :price, :avg_cost, :net_value)",
        positions,
    )
    invested = sum(p["net_value"] or 0 for p in positions)
    conn.execute("DELETE FROM snapshots WHERE substr(taken_at, 1, 10) = substr(?, 1, 10)", (taken_at,))
    conn.execute(
        "INSERT OR REPLACE INTO snapshots(taken_at, cash, invested) VALUES (?, ?, ?)",
        (taken_at, cash, invested),
    )


def positions_df(conn) -> pd.DataFrame:
    return pd.read_sql_query("SELECT * FROM positions ORDER BY net_value DESC", conn)


def snapshots_df(conn) -> pd.DataFrame:
    df = pd.read_sql_query("SELECT * FROM snapshots ORDER BY taken_at", conn)
    df["taken_at"] = pd.to_datetime(df["taken_at"])
    return df


# --- Registro de sincronizaciones ------------------------------------------

def log_sync(conn, started_at: str, finished_at: str, status: str, new: int = 0, updated: int = 0,
             message: str | None = None) -> None:
    conn.execute(
        "INSERT INTO sync_log(started_at, finished_at, status, new, updated, message) VALUES (?, ?, ?, ?, ?, ?)",
        (started_at, finished_at, status, new, updated, message),
    )


def sync_log_df(conn, limit: int = 50) -> pd.DataFrame:
    return pd.read_sql_query("SELECT * FROM sync_log ORDER BY id DESC LIMIT ?", conn, params=(limit,))
