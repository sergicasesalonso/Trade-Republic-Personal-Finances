"""Ventana nativa del panel con pywebview: ``python -m finanzas.agent.window URL``.

Se ejecuta en su propio proceso para que la bandeja del sistema no se bloquee.
Sale con código distinto de 0 si no se puede abrir (el agente abre entonces el
navegador).
"""

import os
import sys

from .. import config

TITLE = "Finanzas"
ICON = config.ROOT / "assets" / "icon" / "app.ico"
APP_USER_MODEL_ID = "Finanzas"


def prefers_light() -> bool:
    """True si Windows usa el tema claro en las apps."""
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return bool(winreg.QueryValueEx(key, "AppsUseLightTheme")[0])
    except OSError:
        return False


def _set_app_id() -> None:
    """Agrupa la ventana en la barra de tareas como «Finanzas», con su icono."""
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except (OSError, AttributeError):
            pass


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print("Uso: python -m finanzas.agent.window URL", file=sys.stderr)
        return 2
    _set_app_id()
    try:
        import webview
    except ImportError:
        return 3
    webview.create_window(TITLE, argv[0], width=1280, height=860, min_size=(400, 560),
                          background_color="#FFFFFF" if prefers_light() else "#000000", text_select=True)
    webview.start(icon=str(ICON) if ICON.exists() else None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
