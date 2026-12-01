"""Rutas y ajustes globales.

Los datos personales viven fuera del repositorio, en la carpeta de datos del
usuario (``%LOCALAPPDATA%\\Finanzas`` en Windows, ``~/Library/Application
Support/Finanzas`` en macOS, ``~/.local/share/Finanzas`` en Linux). La variable
de entorno ``FINANZAS_DATA_DIR`` permite usar otra carpeta.

Las versiones anteriores guardaban todo en ``<repo>/data``. La primera vez que
se usa la carpeta nueva se copia allí la base de datos antigua (y los datos de
ejemplo); los ficheros antiguos nunca se borran.
"""

import os
import shutil
from pathlib import Path

from platformdirs import user_data_dir

APP_NAME = "Finanzas"

ROOT = Path(__file__).resolve().parent.parent
LEGACY_DATA_DIR = ROOT / "data"

# ``shared/`` del repositorio es la fuente; el paquete lleva una copia
# (``finanzas/_shared``, al día con scripts/sync_shared.sh) para cuando se
# instala sin el repositorio.
REPO_SHARED_DIR = ROOT / "shared"
PACKAGED_SHARED_DIR = Path(__file__).resolve().parent / "_shared"


def shared_dir(repo: Path = REPO_SHARED_DIR, packaged: Path = PACKAGED_SHARED_DIR) -> Path:
    return repo if (repo / "categories.json").is_file() else packaged


SHARED_DIR = shared_dir()


def default_data_dir() -> Path:
    """Carpeta de datos: ``FINANZAS_DATA_DIR`` o la carpeta de datos del usuario."""
    override = os.environ.get("FINANZAS_DATA_DIR")
    if override:
        return Path(override).expanduser()
    return Path(user_data_dir(APP_NAME, appauthor=False))


DATA_DIR = default_data_dir()
RAW_DIR = DATA_DIR / "raw"
DB_PATH = DATA_DIR / "finanzas.db"
DEMO_DIR = DATA_DIR / "demo"
EVENTS_FILE = RAW_DIR / "all_events.json"
COOKIES_FILE = DATA_DIR / "tr_cookies.txt"
LOCK_FILE = DATA_DIR / "sync.lock"


def migrate_legacy_data(legacy_dir: Path = LEGACY_DATA_DIR, data_dir: Path | None = None) -> list[Path]:
    """Copia (una sola vez) los datos de ``<repo>/data`` a la carpeta nueva.

    Solo copia lo que todavía no existe en el destino y nunca borra el origen.
    Devuelve las rutas creadas.
    """
    data_dir = Path(data_dir or DATA_DIR)
    if legacy_dir.resolve() == data_dir.resolve():
        return []
    copied: list[Path] = []
    legacy_db = legacy_dir / "finanzas.db"
    if legacy_db.is_file() and not (data_dir / "finanzas.db").exists():
        data_dir.mkdir(parents=True, exist_ok=True)
        copied.append(Path(shutil.copy2(legacy_db, data_dir / "finanzas.db")))
    legacy_demo = legacy_dir / "demo"
    if legacy_demo.is_dir() and not (data_dir / "demo").exists():
        data_dir.mkdir(parents=True, exist_ok=True)
        copied.append(Path(shutil.copytree(legacy_demo, data_dir / "demo")))
    return copied


# Si no se ha elegido otra carpeta, se recuperan los datos de la versión anterior.
if "FINANZAS_DATA_DIR" not in os.environ:
    try:
        migrate_legacy_data()
    except OSError:
        pass  # sin permisos o disco lleno: se seguirá trabajando con la carpeta nueva
