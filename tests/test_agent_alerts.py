from dataclasses import replace
from datetime import date, datetime

import pandas as pd

from finanzas import budget, db
from finanzas.agent import alerts


def _plan(spent=0.0, budget_=1000.0, today_left=20.0, per_day=25.0, days_left=10, month="2026-11"):
    return budget.DailyPlan(month, budget_, "límite", spent, 0, 0, budget_, spent, 0, 30, days_left,
                            budget_ - spent, per_day, today_left, None, pd.DataFrame())


def test_daily_due_window_and_once_a_day():
    assert not alerts.daily_due(datetime(2026, 11, 30, 8, 59), 9, None)
    assert alerts.daily_due(datetime(2026, 11, 30, 9, 0), 9, None)
    assert alerts.daily_due(datetime(2026, 11, 30, 12, 30), 9, "2026-11-29")
    assert not alerts.daily_due(datetime(2026, 11, 30, 13, 0), 9, None)  # demasiado tarde
    assert not alerts.daily_due(datetime(2026, 11, 30, 10, 0), 9, "2026-11-30")


def test_daily_notice_text():
    n = alerts.daily_notice(_plan(today_left=23.5, per_day=30))
    assert n.title == "Hoy puedes gastar 23,50 €" and "30,00 €" in n.body and "10 días" in n.body
    over = alerts.daily_notice(_plan(today_left=-5))
    assert "pasado" in over.title and "5,00 €" in over.body
    assert alerts.daily_notice(_plan(today_left=None)) is None
    assert alerts.daily_notice(None) is None


def test_budget_thresholds_once_per_month():
    notices, state = alerts.budget_alerts(_plan(spent=700), None)
    assert notices == [] and state == {"month": "2026-11", "sent": []}

    notices, state = alerts.budget_alerts(_plan(spent=810), state)
    assert [n.title for n in notices] == ["Llevas el 80 % del presupuesto del mes"]
    assert state == {"month": "2026-11", "sent": [80]}
    assert alerts.budget_alerts(_plan(spent=850), state)[0] == []

    notices, state = alerts.budget_alerts(_plan(spent=1010), state)
    assert notices[0].title == "Has llegado a tu presupuesto del mes" and "10,00 € de más" in notices[0].body
    assert state["sent"] == [80, 100]
    assert alerts.budget_alerts(_plan(spent=1200), state)[0] == []

    # Mes nuevo: se vuelve a avisar.
    notices, state = alerts.budget_alerts(_plan(spent=900, month="2026-12"), state)
    assert len(notices) == 1 and state == {"month": "2026-12", "sent": [80]}


def test_jumping_past_both_thresholds_sends_one_notice():
    notices, state = alerts.budget_alerts(_plan(spent=1100), {})
    assert len(notices) == 1 and "llegado" in notices[0].title and state["sent"] == [80, 100]


def test_no_budget_no_alerts():
    assert alerts.budget_alerts(replace(_plan(), budget=None), None) == ([], {})


def test_current_plan_reads_the_database(tmp_path):
    path = tmp_path / "finanzas.db"
    assert alerts.current_plan(path) is None
    with db.connect(path) as conn:
        db.upsert_transactions(conn, [{"id": "a", "timestamp": "2026-11-02T10:00:00", "date": "2026-11-02",
                                       "title": "Mercadona", "subtitle": "", "amount": -40.0, "currency": "EUR",
                                       "event_type": "CARD_SUCCESSFUL_TRANSACTION"}])
        db.set_budget(conn, "*", db.TOTAL, 600)
    plan = alerts.current_plan(path, date(2026, 11, 10))
    assert plan.budget == 600 and plan.spent == 40
