import os
from datetime import date

from finanzas import db
from finanzas.ui import data


def test_cache_key_changes_when_the_database_changes(tmp_path):
    path = tmp_path / "finanzas.db"
    today = date(2026, 11, 30)
    assert data.cache_key(path, False, today) == (str(path), 0, False, "2026-11-30")

    with db.connect(path):
        pass
    first = data.cache_key(path, False, today)
    assert first[1] > 0
    # Abrir y leer no cambia la clave (si no, el panel se recargaría sin parar).
    with db.connect(path) as conn:
        db.transactions_df(conn)
    assert data.cache_key(path, False, today) == first

    os.utime(path, ns=(first[1] - 10**9, first[1] - 10**9))  # como si fuera de hace 1 s
    first = data.cache_key(path, False, today)
    with db.connect(path) as conn:
        db.set_budget(conn, "*", db.SAVINGS, 100)
    assert data.cache_key(path, False, today)[1] != first[1]


def test_cache_key_includes_demo_flag_and_day(tmp_path):
    path = tmp_path / "finanzas.db"
    a = data.cache_key(path, False, date(2026, 11, 30))
    assert data.cache_key(path, True, date(2026, 11, 30)) != a
    assert data.cache_key(path, False, date(2026, 12, 1)) != a


def test_read_lists_current_month_first(tmp_path):
    path = tmp_path / "finanzas.db"
    with db.connect(path):
        pass
    d = data.read(path, date(2026, 11, 30))
    assert d.months == ["2026-11"] and d.tx.empty
