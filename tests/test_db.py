import sqlite3

import pytest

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


def test_icon_hint_is_stored_and_used_when_recategorizing(tmp_path):
    from finanzas.importer import events_to_rows

    event = {"id": "1", "timestamp": "2024-06-01T12:00:00.000+0000", "title": "Tienda de barrio",
             "eventType": "CARD_TRANSACTION", "status": "EXECUTED", "icon": "logos/merchant-fallback-groceries/v2",
             "amount": {"value": -4.5, "currency": "EUR"}}
    with db.connect(tmp_path / "t.db") as conn:
        db.upsert_transactions(conn, events_to_rows([event]))
        assert db.transactions_df(conn)["category"].tolist() == ["Supermercado"]
        # Una fila sin pista (p. ej. de una importación antigua) no borra la que había.
        row = events_to_rows([{**event, "icon": None}])
        db.upsert_transactions(conn, row)
        conn.execute("UPDATE transactions SET category = 'Otros gastos'")
        db.recategorize_all(conn)
        assert db.transactions_df(conn)["category"].tolist() == ["Supermercado"]


def test_upsert_counts_only_real_changes(tmp_path):
    rows = [_tx(1, "Mercadona", "CARD_TRANSACTION", -10.0), _tx(2, "Glovo", "CARD_TRANSACTION", -5.0)]
    with db.connect(tmp_path / "t.db") as conn:
        assert db.upsert_transactions(conn, rows) == (2, 0)
        assert db.upsert_transactions(conn, rows) == (0, 0)
        assert db.upsert_transactions(conn, [{**rows[0], "amount": -12.0}, rows[1]]) == (0, 1)
        assert conn.execute("SELECT amount FROM transactions WHERE id = '1'").fetchone()[0] == -12.0


def test_one_snapshot_per_day(tmp_path):
    pos = [{"isin": "X", "name": "X", "quantity": 1.0, "price": 10.0, "avg_cost": 9.0, "net_value": 10.0}]
    with db.connect(tmp_path / "t.db") as conn:
        db.save_portfolio(conn, pos, 100.0, "2024-06-01T09:00:00")
        db.save_portfolio(conn, pos, 120.0, "2024-06-01T18:30:00")
        db.save_portfolio(conn, pos, 130.0, "2024-06-02T08:00:00")
        snaps = db.snapshots_df(conn)
    assert snaps["cash"].tolist() == [120.0, 130.0]
    assert snaps["taken_at"].dt.strftime("%H:%M").tolist() == ["18:30", "08:00"]


def test_settings_roundtrip(tmp_path):
    with db.connect(tmp_path / "t.db") as conn:
        assert db.get_setting(conn, "x", 3) == 3
        db.set_setting(conn, "x", {"a": [1, 2]})
        assert db.get_setting(conn, "x") == {"a": [1, 2]}
        db.set_setting(conn, "x", None)
        assert db.get_setting(conn, "x") is None


def _tx(i, title, event_type, amount):
    return {"id": str(i), "timestamp": "2024-06-01T12:00:00", "date": "2024-06-01", "title": title,
            "subtitle": "", "event_type": event_type, "amount": amount, "currency": "EUR"}


def test_delete_category_moves_transactions_rules_and_budgets(tmp_path):
    with db.connect(tmp_path / "t.db") as conn:
        db.save_category(conn, "Café", "gasto")
        db.add_rule(conn, "starbucks", "Café")
        db.upsert_transactions(conn, [_tx(1, "Starbucks", "CARD_TRANSACTION", -4.0),
                                      _tx(2, "Ryanair", "CARD_TRANSACTION", -40.0)])
        db.set_budget(conn, "*", "Café", 30)
        db.set_budget(conn, "*", "Viajes", 100)

        assert db.delete_category(conn, "Café", "Restaurantes y bares") == 1
        assert db.delete_category(conn, "Viajes", "Otros gastos") == 1

        cats = set(db.categories_df(conn)["name"])
        assert "Café" not in cats and "Viajes" not in cats
        assert db.user_rules(conn) == [("starbucks", "Restaurantes y bares")]
        assert db.budgets_for_month(conn, "2024-06") == {"Restaurantes y bares": 30, "Otros gastos": 100}
        tx = db.transactions_df(conn).set_index("id")["category"]
        assert tx["1"] == "Restaurantes y bares" and tx["2"] == "Otros gastos"

        # Ni la próxima sincronización ni volver a abrir la base la resucitan.
        db.upsert_transactions(conn, [_tx(2, "Ryanair", "CARD_TRANSACTION", -40.0),
                                      _tx(3, "Vueling", "CARD_TRANSACTION", -60.0)])
        db.recategorize_all(conn)
        assert set(db.transactions_df(conn)["category"]) == {"Restaurantes y bares", "Otros gastos"}
    with db.connect(tmp_path / "t.db") as conn:
        assert "Viajes" not in set(db.categories_df(conn)["name"])

        # Si se vuelve a crear, vuelve a usarse.
        db.save_category(conn, "Viajes", "gasto")
        db.recategorize_all(conn)
        assert db.transactions_df(conn).set_index("id")["category"]["3"] == "Viajes"


def test_delete_category_chains_redirects(tmp_path):
    with db.connect(tmp_path / "t.db") as conn:
        db.delete_category(conn, "Viajes", "Transporte")
        db.delete_category(conn, "Transporte", "Otros gastos")
        db.upsert_transactions(conn, [_tx(1, "Ryanair", "CARD_TRANSACTION", -40.0)])
        assert db.transactions_df(conn)["category"].tolist() == ["Otros gastos"]


def test_reopening_recategorizes_when_shared_rules_change(tmp_path):
    path = tmp_path / "t.db"
    with db.connect(path) as conn:
        db.upsert_transactions(conn, [_tx(1, "Amigo", "PAYMENT_BIZUM_C2C_INCOMING", 20.0),
                                      _tx(2, "Amigo", "PAYMENT_BIZUM_C2C_INCOMING", 30.0)])
        # Como lo habrían dejado las reglas antiguas, y una corrección manual.
        conn.execute("UPDATE transactions SET category = 'Nómina e ingresos'")
        db.set_category(conn, "2", "Movimientos internos")
        db.set_setting(conn, db.RULES_FINGERPRINT, "reglas-antiguas")
    with db.connect(path) as conn:
        tx = db.transactions_df(conn).set_index("id")["category"]
        assert tx["1"] == "Reembolsos" and tx["2"] == "Movimientos internos"
        assert db.get_setting(conn, db.RULES_FINGERPRINT) == db.rules_fingerprint()


def test_delete_category_validates_names(tmp_path):
    with db.connect(tmp_path / "t.db") as conn:
        with pytest.raises(ValueError):
            db.delete_category(conn, "Viajes", "Viajes")
        with pytest.raises(ValueError):
            db.delete_category(conn, "No existe", "Viajes")
        with pytest.raises(ValueError):
            db.delete_category(conn, "Viajes", "No existe")
