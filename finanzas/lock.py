"""Cerrojo entre procesos (fichero en la carpeta de datos) para que la app y el
agente nunca sincronicen a la vez.

Usa el bloqueo del sistema operativo (``msvcrt`` en Windows, ``flock`` en el
resto), así que si el proceso muere el cerrojo se libera solo. Quien lo tiene
apunta su pid en el fichero y lo vacía al soltarlo.

``is_locked()`` nunca coge el cerrojo (si lo cogiera un instante, una
sincronización que empezara justo entonces se encontraría «ocupado»):

- En Windows el primer byte del fichero queda bloqueado mientras alguien tiene
  el cerrojo, así que leerlo falla.
- En el resto, ``flock`` no impide leer: se mira si el proceso del pid apuntado
  sigue vivo.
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
            try:
                fh.seek(0)
                fh.truncate()  # sin pid: nadie lo tiene
                fh.flush()
            except OSError:
                pass
            _unlock(fh)
        finally:
            fh.close()

    def is_locked(self) -> bool:
        """True si alguien (otro proceso u objeto) tiene el cerrojo ahora mismo. No lo coge."""
        if self._fh is not None:
            return True
        try:
            with open(self.path, encoding="utf-8") as fh:
                text = fh.read(64)
        except FileNotFoundError:
            return False
        except OSError:  # Windows: el primer byte está bloqueado por quien tiene el cerrojo
            return True
        if os.name == "nt":
            return False  # se ha podido leer: nadie lo tiene
        pid = _pid(text)
        return pid is not None and _alive(pid)

    def __enter__(self):
        if not self.acquire():
            raise BlockingIOError("Ya hay una sincronización en curso.")
        return self

    def __exit__(self, *exc):
        self.release()


def _pid(text: str) -> int | None:
    try:
        return int(text.split()[0])
    except (IndexError, ValueError):
        return None


def _alive(pid: int) -> bool:
    """True si el proceso existe (solo fuera de Windows: allí ``os.kill`` lo terminaría)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # existe, pero es de otro usuario
    except OSError:
        return False
    return True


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
