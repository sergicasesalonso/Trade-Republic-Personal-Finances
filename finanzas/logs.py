"""Registro en ficheros rotativos dentro de la carpeta de datos (``logs/``).

Cada tipo de proceso escribe en su propio fichero (``cli.log``, ``agent.log``,
``dashboard.log``), porque en Windows un fichero abierto por otro proceso no se
puede rotar.

pytr instala un manejador de consola con colores en cada logger que crea y
escribe en inglés ("Trying to resume websession..."). ``quiet_pytr`` lo quita,
sube su nivel a WARNING y lo manda al fichero.
"""

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import config

MAX_BYTES = 1_000_000
BACKUPS = 3
FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
PYTR_LOGGERS = ("api", "pytr", "dl", "timeline", "event", "portfolio")

_handlers: dict[Path, RotatingFileHandler] = {}
_current: str = "cli.log"


def log_dir() -> Path:
    return Path(config.DATA_DIR) / "logs"


def handler(name: str | None = None) -> logging.Handler:
    """Manejador rotativo para ``logs/<name>`` (uno por fichero y proceso)."""
    path = log_dir() / (name or _current)
    h = _handlers.get(path)
    if h is None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            h = RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8", delay=True)
        except OSError:
            return logging.NullHandler()
        h.setFormatter(logging.Formatter(FORMAT))
        _handlers[path] = h
    return h


def setup(name: str, level: int = logging.INFO) -> logging.Logger:
    """Envía el logger ``finanzas`` (y pytr) a ``logs/<name>``. Devuelve el logger."""
    global _current
    _current = name
    logger = logging.getLogger("finanzas")
    logger.setLevel(level)
    h = handler(name)
    if h not in logger.handlers:
        logger.addHandler(h)
    logger.propagate = False
    quiet_pytr()
    return logger


def _is_console(h: logging.Handler) -> bool:
    return isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)


def quiet_pytr(*loggers: logging.Logger) -> None:
    """Quita la salida por consola de pytr: solo WARNING o más grave, y al fichero."""
    targets = list(loggers) or [logging.getLogger(n) for n in PYTR_LOGGERS]
    h = handler()
    for logger in targets:
        for existing in list(logger.handlers):
            if _is_console(existing):
                logger.removeHandler(existing)
        logger.setLevel(logging.WARNING)
        if h not in logger.handlers:
            logger.addHandler(h)
        logger.propagate = False
