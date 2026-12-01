"""«Iniciar con Windows»: un acceso directo a ``finanzas agent --background`` en la
carpeta Inicio del usuario (el mismo que crea ``install.ps1``).

En otros sistemas no hace nada. Todas las funciones aceptan la carpeta y la
función que crea el acceso directo, para poder probarlas sin tocar Windows.
"""

import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .. import config

SHORTCUT_NAME = "Finanzas.lnk"
IS_WINDOWS = os.name == "nt"


@dataclass(frozen=True)
class Shortcut:
    target: Path
    arguments: str
    workdir: Path
    icon: Path
    description: str = "Finanzas: sincroniza Trade Republic en segundo plano"


def startup_dir() -> Path | None:
    """Carpeta Inicio del usuario (None fuera de Windows)."""
    if not IS_WINDOWS:
        return None
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def gui_python(executable: str | None = None) -> Path:
    """``pythonw.exe`` junto al intérprete actual (sin ventana de consola), si existe."""
    exe = Path(executable or sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return pythonw if pythonw.exists() else exe


def agent_shortcut(executable: str | None = None) -> Shortcut:
    return Shortcut(target=gui_python(executable), arguments="-m finanzas agent --background",
                    workdir=config.ROOT, icon=config.ROOT / "assets" / "icon" / "app.ico")


def _ps_quote(value) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def create_shortcut(path: Path, sc: Shortcut) -> None:
    """Crea el ``.lnk`` con WScript.Shell (pywin32 si está, si no PowerShell)."""
    try:
        from win32com.client import Dispatch  # type: ignore[import-not-found]
    except ImportError:
        Dispatch = None
    if Dispatch is not None:
        link = Dispatch("WScript.Shell").CreateShortCut(str(path))
        link.TargetPath, link.Arguments = str(sc.target), sc.arguments
        link.WorkingDirectory, link.IconLocation = str(sc.workdir), f"{sc.icon},0"
        link.Description = sc.description
        link.save()
        return
    script = (
        f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut({_ps_quote(path)}); "
        f"$s.TargetPath = {_ps_quote(sc.target)}; $s.Arguments = {_ps_quote(sc.arguments)}; "
        f"$s.WorkingDirectory = {_ps_quote(sc.workdir)}; $s.IconLocation = {_ps_quote(f'{sc.icon},0')}; "
        f"$s.Description = {_ps_quote(sc.description)}; $s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], check=True,
                   capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def is_enabled(folder: Path | None = None) -> bool:
    folder = folder or startup_dir()
    return folder is not None and (folder / SHORTCUT_NAME).exists()


def enable(folder: Path | None = None, creator: Callable[[Path, Shortcut], None] = create_shortcut,
           shortcut: Shortcut | None = None) -> bool:
    """Crea el acceso directo. False si no se puede (no es Windows)."""
    folder = folder or startup_dir()
    if folder is None:
        return False
    folder.mkdir(parents=True, exist_ok=True)
    creator(folder / SHORTCUT_NAME, shortcut or agent_shortcut())
    return True


def disable(folder: Path | None = None) -> bool:
    folder = folder or startup_dir()
    if folder is None:
        return False
    (folder / SHORTCUT_NAME).unlink(missing_ok=True)
    return True


def set_enabled(on: bool, folder: Path | None = None,
                creator: Callable[[Path, Shortcut], None] = create_shortcut) -> bool:
    """Activa o desactiva el inicio con Windows y lo recuerda en los ajustes."""
    from .. import prefs

    done = enable(folder, creator) if on else disable(folder)
    if done:
        try:
            prefs.put(prefs.AUTOSTART, bool(on))
        except Exception:  # noqa: BLE001 - el acceso directo manda; el ajuste es solo informativo
            pass
    return done
