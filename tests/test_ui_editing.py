import pytest

from finanzas import db
from finanzas.ui import editing


def _tx(i, title, amount=-10.0):
    return {"id": f"t{i}", "timestamp": f"2026-11-0{i}T10:00:00", "date": f"2026-11-0{i}", "title": title,
            "subtitle": "", "event_type": "CARD_SUCCESSFUL_TRANSACTION", "amount": amount, "currency": "EUR"}


@pytest.fixture
def conn(tmp_path):
    with db.connect(tmp_path / "finanzas.db") as c:
        db.save_category(c, "Café", "gasto")
        db.add_rule(c, "starbucks", "Café")
        db.upsert_transactions(c, [_tx(1, "Starbucks"), _tx(2, "Starbucks")])
        db.set_budget(c, "*", "Café", 30)
        yield c


def _index(c, name):
    names = db.categories_df(c)["name"].tolist()
    return names.index(name)


def test_deleting_a_row_reassigns_its_transactions(conn):
    original = db.categories_df(conn)
    state = {"edited_rows": {}, "added_rows": [], "deleted_rows": [_index(conn, "Café")]}
    assert editing.deleted_names(original, state) == ["Café"]
    out = editing.apply_category_changes(conn, original, state, "Restaurantes y bares")
    assert out["deleted"] == 1 and out["moved"] == 2
    cats = db.categories_df(conn)["name"].tolist()
    assert "Café" not in cats
    assert set(db.transactions_df(conn)["category"]) == {"Restaurantes y bares"}
    assert db.rules_df(conn)["category"].tolist() == ["Restaurantes y bares"]
    assert db.budgets_for_month(conn, "2026-11") == {"Restaurantes y bares": 30}


def test_deleting_needs_a_valid_target(conn):
    original = db.categories_df(conn)
    state = {"deleted_rows": [_index(conn, "Café")]}
    with pytest.raises(ValueError):
        editing.apply_category_changes(conn, original, state, None)
    with pytest.raises(ValueError):
        editing.apply_category_changes(conn, original, state, "Café")


def test_edit_add_and_rename(conn):
    original = db.categories_df(conn)
    i = _index(conn, "Café")
    j = _index(conn, "Intereses")
    state = {"edited_rows": {i: {"name": "Cafeterías", "fixed": True}, j: {"baseline": False}},
             "added_rows": [{"name": " Mascotas ", "kind": "gasto", "baseline": True}], "deleted_rows": []}
    out = editing.apply_category_changes(conn, original, state)
    assert out == {"saved": 3, "renamed": 1, "deleted": 0, "moved": 2}
    cats = db.categories_df(conn).set_index("name")
    assert bool(cats.loc["Cafeterías", "fixed"]) and "Café" not in cats.index
    assert not bool(cats.loc["Intereses", "baseline"])
    assert not bool(cats.loc["Mascotas", "baseline"])  # solo los ingresos pueden ser habituales


def test_merchant_rule_applies_to_past_and_future(conn):
    db.upsert_transactions(conn, [_tx(3, "SUMUP  *BAR  PEPE SL"), _tx(4, "Bar Pepe")])
    tx = db.transactions_df(conn)
    assert tx.loc[tx["id"] == "t3", "merchant"].item() == "Bar Pepe"
    n = editing.apply_merchant_rule(conn, "Bar Pepe", "Restaurantes y bares")
    assert n == 2
    db.upsert_transactions(conn, [_tx(5, "SUMUP *BAR PEPE")])
    tx = db.transactions_df(conn).set_index("id")
    assert tx.loc["t5", "category"] == "Restaurantes y bares"
    editing.apply_merchant_rule(conn, "Bar Pepe", "Ocio y suscripciones")
    assert db.rules_df(conn)["pattern"].tolist().count(editing.merchant_pattern("Bar Pepe")) == 1


def test_merchant_rule_wins_over_older_matching_rules(conn):
    # La regla «starbucks» -> Café ya encaja con este comercio: la nueva tiene que mandar.
    assert editing.apply_merchant_rule(conn, "Starbucks", "Restaurantes y bares") == 2
    assert set(db.transactions_df(conn)["category"]) == {"Restaurantes y bares"}
    db.upsert_transactions(conn, [_tx(3, "Starbucks")])
    assert db.transactions_df(conn).set_index("id").loc["t3", "category"] == "Restaurantes y bares"
    # Una regla añadida a mano después sigue detrás; otra vez «Aplicar siempre» la adelanta.
    db.add_rule(conn, "star", "Ocio y suscripciones")
    db.recategorize_all(conn)
    assert set(db.transactions_df(conn)["category"]) == {"Restaurantes y bares"}
    editing.apply_merchant_rule(conn, "Starbucks", "Café")
    assert set(db.transactions_df(conn)["category"]) == {"Café"}
    assert db.user_rules(conn)[0] == (editing.merchant_pattern("Starbucks"), "Café")
