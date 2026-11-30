"""Cerrojo entre procesos (fichero en la carpeta de datos) para que la app y el
agente nunca sincronicen a la vez.

Usa el bloqueo del sistema operativo (``msvcrt`` en Windows, ``flock`` en el
resto), así que si el proceso muere el cerrojo se libera solo.
"""

import os
from datetime import datetime
from pathlib import Path

from . import config


class SyncLock:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or config.LOCK_FILE)
        self._fh = None

    @property
    def held(self) -> bool:
        return self._fh is not None

    def acquire(self) -> bool:
        """Intenta coger el cerrojo sin esperar. False si otro lo tiene."""
        if self._fh is not None:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+", encoding="utf-8")  # se cierra en release()
        try:
            _lock(fh)
        except OSError:
            fh.close()
            return False
        fh.seek(0)
        fh.truncate()
        fh.write(f"{os.getpid()} {datetime.now().isoformat(timespec='seconds')}\n")
        fh.flush()
        self._fh = fh
        return True

    def release(self) -> None:
        fh, self._fh = self._fh, None
        if fh is None:
            return
        try:
            _unlock(fh)
        finally:
            fh.close()

    def is_locked(self) -> bool:
        """True si otro (proceso u objeto) tiene el cerrojo ahora mismo."""
        if self._fh is not None:
            return True
        if not self.acquire():
            return True
        self.release()
        return False

    def __enter__(self):
        if not self.acquire():
            raise BlockingIOError("Ya hay una sincronización en curso.")
        return self

    def __exit__(self, *exc):
        self.release()


if os.name == "nt":
    import msvcrt

    def _lock(fh) -> None:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(fh) -> None:
        fh.seek(0)
        try:
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
else:
    import fcntl

    def _lock(fh) -> None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fh) -> None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
