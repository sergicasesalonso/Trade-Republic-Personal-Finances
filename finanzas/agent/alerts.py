"""Qué avisos mandar: el diario («Hoy puedes gastar X €») y los del presupuesto del
mes (80 % y 100 %, como mucho una vez al mes cada uno). Lógica pura más una
función que lee el plan del mes de la base de datos.
"""

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from .. import budget, config, db
from ..ui import fmt

THRESHOLDS = (80, 100)
DAILY_WINDOW_HOURS = 4  # si el PC se enciende tarde, el aviso diario aún sale dentro de este margen


@dataclass(frozen=True)
class Notice:
    title: str
    body: str


def current_plan(db_path: Path | None = None, today: date | None = None) -> budget.DailyPlan | None:
    """Plan del mes en curso según la base real. None si no hay movimientos."""
    path = Path(db_path or config.DB_PATH)
    if not path.exists():
        return None
    today = today or date.today()
    month = today.strftime("%Y-%m")
    with db.connect(path) as conn:
        tx = db.transactions_df(conn)
        budgets = db.budgets_for_month(conn, month)
    if tx.empty:
        return None
    return budget.daily_plan(tx, budgets, month, today)


def daily_due(now: datetime, hour: int, last_sent: str | None) -> bool:
    """True si toca el aviso diario: ya es la hora (con margen) y hoy no se ha mandado."""
    if last_sent == now.date().isoformat():
        return False
    return hour <= now.hour < hour + DAILY_WINDOW_HOURS


def daily_notice(plan: budget.DailyPlan | None) -> Notice | None:
    if plan is None or plan.today_left is None or plan.per_day is None:
        return None
    days = f"quedan {plan.days_left} día{'s' if plan.days_left != 1 else ''}"
    if plan.today_left >= 0:
        return Notice(f"Hoy puedes gastar {fmt.eur(plan.today_left)}",
                      f"Presupuesto diario {fmt.eur(plan.per_day)} · {days} del mes.")
    return Notice("Hoy ya te has pasado del presupuesto diario",
                  f"Llevas {fmt.eur(-plan.today_left)} de más. Mañana se recalcula: {days}.")


def budget_alerts(plan: budget.DailyPlan | None, sent: dict | None) -> tuple[list[Notice], dict]:
    """Avisos de presupuesto pendientes y el nuevo estado a guardar.

    ``sent`` = {"month": "YYYY-MM", "sent": [80, ...]}. Si se pasa de golpe del 70 %
    al 105 %, solo se avisa del 100 % (y el 80 % queda marcado como enviado).
    """
    if plan is None or not plan.budget:
        return [], sent or {}
    state = sent if (sent or {}).get("month") == plan.month else {"month": plan.month, "sent": []}
    done = set(state.get("sent") or [])
    ratio = plan.spent / plan.budget
    crossed = [t for t in THRESHOLDS if ratio * 100 >= t]
    new = [t for t in crossed if t not in done]
    if not new:
        return [], state
    top = max(new)
    left = plan.budget - plan.spent
    if top >= 100:
        notice = Notice("Has llegado a tu presupuesto del mes",
                        f"Has gastado {fmt.eur(plan.spent)} de {fmt.eur(plan.budget)}"
                        + (f" ({fmt.eur(-left)} de más)." if left < 0 else "."))
    else:
        notice = Notice(f"Llevas el {top} % del presupuesto del mes",
                        f"Has gastado {fmt.eur(plan.spent)} de {fmt.eur(plan.budget)}. Te quedan {fmt.eur(left)}.")
    return [notice], {"month": plan.month, "sent": sorted(done | set(crossed))}
