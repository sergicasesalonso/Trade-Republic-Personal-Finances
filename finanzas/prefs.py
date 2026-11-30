"""Preferencias de la app de escritorio, guardadas en la tabla ``settings`` de la base real.

Las comparten el panel (Ajustes) y el agente de la bandeja. Siempre se leen de
la base de datos de verdad (``config.DB_PATH``), aunque el panel muestre los
datos de ejemplo.
"""

from pathlib import Path

from . import config, db

SYNC_INTERVAL_HOURS = "sync_interval_hours"
AUTOSTART = "autostart"
DAILY_NOTIFY = "daily_notify"
DAILY_NOTIFY_HOUR = "daily_notify_hour"
BUDGET_ALERTS = "budget_alerts"
# Estado interno del agente
BUDGET_ALERTS_SENT = "budget_alerts_sent"   # {"month": "YYYY-MM", "sent": [80, 100]}
DAILY_NOTIFY_LAST = "daily_notify_last"     # "YYYY-MM-DD" del último aviso diario
LOGIN_PROMPT_LAST = "login_prompt_last"     # time.time() del último aviso de login

DEFAULTS = {
    SYNC_INTERVAL_HOURS: 3,
    AUTOSTART: True,
    DAILY_NOTIFY: True,
    DAILY_NOTIFY_HOUR: 9,
    BUDGET_ALERTS: True,
}
INTERVAL_CHOICES = [1, 2, 3, 6, 12, 24]


def _path(db_path: Path | None) -> Path:
    return Path(db_path or config.DB_PATH)


def get(key: str, db_path: Path | None = None):
    with db.connect(_path(db_path)) as conn:
        return db.get_setting(conn, key, DEFAULTS.get(key))


def put(key: str, value, db_path: Path | None = None) -> None:
    with db.connect(_path(db_path)) as conn:
        db.set_setting(conn, key, value)


def all_prefs(db_path: Path | None = None) -> dict:
    with db.connect(_path(db_path)) as conn:
        return {k: db.get_setting(conn, k, v) for k, v in DEFAULTS.items()}


def sync_interval_hours(db_path: Path | None = None) -> float:
    try:
        value = float(get(SYNC_INTERVAL_HOURS, db_path))
    except (TypeError, ValueError):
        value = DEFAULTS[SYNC_INTERVAL_HOURS]
    return min(max(value, 0.5), 48.0)
