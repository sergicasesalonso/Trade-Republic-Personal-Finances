import sqlite3

from finanzas import db


def _v0_database(path):
    """Una base como las que creaban las primeras versiones (sin user_version)."""
    conn = sqlite3.connect(path)
    conn.executescript(db.SCHEMA)
    conn.executemany("INSERT INTO categories(name, kind, fixed) VALUES (?, ?, ?)", [
        ("Supermercado", "gasto", 0), ("Nómina e ingresos", "ingreso", 0), ("Mi categoría", "gasto", 1),
    ])
    conn.executemany(
        "INSERT INTO transactions(id, timestamp, date, title, subtitle, event_type, amount, currency, "
        "category, category_manual, note) VALUES (?, ?, ?, ?, '', ?, ?, 'EUR', ?, ?, ?)",
        [("a", "2024-06-01T12:00:00", "2024-06-01", "MERCADONA BARCELONA", "CARD_TRANSACTION", -20.0,
          "Supermercado", 0, None),
         ("b", "2024-06-02T12:00:00", "2024-06-02", "Empresa SL", "INCOMING_TRANSFER", 2000.0,
          "Mi categoría", 1, "nota")],
    )
    conn.execute("INSERT INTO rules(pattern, category) VALUES ('empresa', 'Mi categoría')")
    conn.execute("INSERT INTO budgets(month, category, amount) VALUES ('*', '__AHORRO__', 500)")
    conn.execute("INSERT INTO snapshots(taken_at, cash, invested) VALUES ('2024-06-01T10:00:00', 100, 50)")
    conn.commit()
    assert db.schema_version(conn) == 0
    conn.close()


def test_migrates_v0_database_in_place_without_data_loss(tmp_path):
    path = tmp_path / "v0.db"
    _v0_database(path)

    with db.connect(path) as conn:
        assert db.schema_version(conn) == db.SCHEMA_VERSION
        tx = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM transactions")}
        assert tx["a"]["merchant"] == "Mercadona"
        assert tx["b"]["merchant"] == "Empresa"
        assert (tx["b"]["category"], tx["b"]["category_manual"], tx["b"]["note"]) == ("Mi categoría", 1, "nota")
        cats = {r["name"]: dict(r) for r in conn.execute("SELECT * FROM categories")}
        assert cats["Nómina e ingresos"]["baseline"] == 1
        assert cats["Supermercado"]["baseline"] == 0
        assert cats["Mi categoría"]["fixed"] == 1 and cats["Mi categoría"]["baseline"] == 0
        assert "Intereses" in cats  # las categorías por defecto que faltaban se añaden
        assert db.user_rules(conn) == [("empresa", "Mi categoría")]
        assert db.budgets_for_month(conn, "2024-06") == {"__AHORRO__": 500}
        assert len(db.snapshots_df(conn)) == 1
        assert conn.execute("SELECT COUNT(*) FROM sync_log").fetchone()[0] == 0

    # Abrirla otra vez no vuelve a migrar ni cambia nada.
    with db.connect(path) as conn:
        assert db.schema_version(conn) == db.SCHEMA_VERSION
        assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 2


def test_new_database_is_created_at_latest_version(tmp_path):
    with db.connect(tmp_path / "nueva.db") as conn:
        assert db.schema_version(conn) == db.SCHEMA_VERSION
        cols = {r[1] for r in conn.execute("PRAGMA table_info(transactions)")}
        assert "merchant" in cols


def test_failed_migration_is_rolled_back(tmp_path, monkeypatch):
    path = tmp_path / "v0.db"
    _v0_database(path)

    def boom(conn):
        conn.execute("ALTER TABLE transactions ADD COLUMN merchant TEXT")
        raise RuntimeError("fallo a mitad")

    monkeypatch.setattr(db, "MIGRATIONS", [*db.MIGRATIONS[:2], boom])
    try:
        with db.connect(path):
            pass
    except RuntimeError:
        pass
    conn = sqlite3.connect(path)
    assert db.schema_version(conn) == 2
    assert "merchant" not in {r[1] for r in conn.execute("PRAGMA table_info(transactions)")}
    conn.close()

    monkeypatch.undo()
    with db.connect(path) as conn:
        assert db.schema_version(conn) == db.SCHEMA_VERSION


def test_upsert_stores_normalized_merchant(tmp_path):
    with db.connect(tmp_path / "t.db") as conn:
        db.upsert_transactions(conn, [{
            "id": "1", "timestamp": "2024-06-01T12:00:00", "date": "2024-06-01", "title": "SumUp  *Bar Pepe SL",
            "subtitle": "", "event_type": "CARD_TRANSACTION", "amount": -3.0, "currency": "EUR",
        }])
        assert conn.execute("SELECT merchant FROM transactions").fetchone()[0] == "Bar Pepe"


def test_settings_roundtrip(tmp_path):
    with db.connect(tmp_path / "t.db") as conn:
        assert db.get_setting(conn, "x", 3) == 3
        db.set_setting(conn, "x", {"a": [1, 2]})
        assert db.get_setting(conn, "x") == {"a": [1, 2]}
        db.set_setting(conn, "x", None)
        assert db.get_setting(conn, "x") is None
