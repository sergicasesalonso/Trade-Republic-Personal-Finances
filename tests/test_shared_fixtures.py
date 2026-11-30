"""Vectores compartidos con la app nativa (shared/fixtures). Si cambia el
comportamiento, hay que actualizar los fixtures y ambas implementaciones."""

import json
import math
import re
from datetime import date

import pytest

from finanzas import budget, db
from finanzas.categories import categorize, icon_hint, normalize_merchant, spec
from finanzas.config import SHARED_DIR
from finanzas.importer import event_to_row

FIXTURES = SHARED_DIR / "fixtures"


def _load(name: str) -> list[dict]:
    with open(FIXTURES / name, encoding="utf-8") as f:
        return json.load(f)["cases"]


def _close(a, b) -> bool:
    if a is None or b is None:
        return a is b
    if isinstance(a, float) or isinstance(b, float):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-6)
    return a == b


@pytest.mark.parametrize("case", _load("categorize.json"), ids=lambda c: f"{c['title']}-{c['eventType']}")
def test_categorize_fixture(case):
    rules = [(r["pattern"], r["category"]) for r in case["userRules"]]
    assert categorize(case["title"], case["eventType"], case["amount"], rules) == case["expected"]


@pytest.mark.parametrize("case", _load("category_hints.json"), ids=lambda c: f"{c['icon'][:30]}-{c['title']}")
def test_category_hints_fixture(case):
    assert icon_hint(case["icon"]) == case["hint"]
    assert categorize(case["title"], case["eventType"], case["amount"], [], case["hint"]) == case["expected"]


@pytest.mark.parametrize("case", _load("merchants.json"), ids=lambda c: c["title"] or "vacío")
def test_merchants_fixture(case):
    assert normalize_merchant(case["title"]) == case["expected"]


def _all_patterns() -> list[str]:
    s = spec()
    return ([r["pattern"] for r in s["merchantRules"]]
            + [st["pattern"] for st in s["merchantNormalization"]["steps"]]
            + [s["iconHints"]["pattern"]])


# Sintaxis que acepta Python pero no ICU (NSRegularExpression), o al revés.
_NOT_PORTABLE = re.compile(r"\(\?P|\(\?>|\(\?#|(?<!\\)[*+?}]\+|\\Z|\(\?[aiLmsux]+\)")


@pytest.mark.parametrize("pattern", _all_patterns())
def test_patterns_are_portable_to_icu(pattern):
    re.compile(pattern)
    assert not _NOT_PORTABLE.search(pattern), pattern


@pytest.mark.parametrize("step", spec()["merchantNormalization"]["steps"], ids=lambda s: s["pattern"][:20])
def test_normalization_replacements_are_literal(step):
    assert "\\" not in step["replacement"] and "$" not in step["replacement"]


@pytest.mark.parametrize("case", _load("events.json"), ids=lambda c: c["event"]["id"])
def test_events_fixture(case):
    row = event_to_row(case["event"])
    if case["expected"] is None:
        assert row is None
    else:
        assert {k: v for k, v in row.items() if k != "timestamp"} == case["expected"]


@pytest.mark.parametrize("case", _load("daily_plan.json"), ids=lambda c: c["name"])
def test_daily_plan_fixture(case, tmp_path):
    with db.connect(tmp_path / "t.db") as conn:
        db.upsert_transactions(conn, case["transactions"])
        for tx_id, cat in case["manualCategories"].items():
            db.set_category(conn, tx_id, cat)
        for cat, amount in case["budgets"].items():
            db.set_budget(conn, "*", cat, amount)
        df = db.transactions_df(conn)
        budgets = db.budgets_for_month(conn, case["month"])
    plan = budget.daily_plan(df, budgets, case["month"], date.fromisoformat(case["today"]))
    expected = case["expected"]
    for key, value in expected.items():
        if key == "categories":
            got = plan.categories.to_dict("records")
            assert len(got) == len(value)
            for g, e in zip(got, value, strict=True):
                assert all(_close(g[k], e[k]) for k in e), (g, e)
        else:
            assert _close(getattr(plan, key), value), (key, getattr(plan, key), value)


def _apply_delta(previous: str, delta: str) -> str:
    """Usa la implementación de pytr, que es la que procesa los mensajes reales."""
    from types import SimpleNamespace

    from pytr.api import TradeRepublicApi

    stub = SimpleNamespace(_previous_responses={"1": previous})
    return TradeRepublicApi._calculate_delta(stub, "1", delta)


@pytest.mark.parametrize("case", _load("ws_delta.json"), ids=lambda c: c["delta"][:12])
def test_ws_delta_fixture(case):
    assert _apply_delta(case["previous"], case["delta"]) == case["expected"]
