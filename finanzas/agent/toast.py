"""Notificaciones de Windows (``win11toast``), con ``pystray`` como alternativa.

Para que Windows muestre «Finanzas» y su icono (y no «Python»), el agente
registra un AppUserModelID propio en ``HKCU\\Software\\Classes\\AppUserModelId``.
"""

import logging
import os
import threading
from collections.abc import Callable

from .. import config

log = logging.getLogger("finanzas.agent")
APP_ID = "Finanzas"
ICON_PNG = config.ROOT / "assets" / "icon" / "app-256.png"

# Al pulsar el aviso no se abre ningún programa: el agente recibe el evento.
_XML = """
<toast activationType="foreground" launch="finanzas" scenario="{scenario}">
    <visual>
        <binding template='ToastGeneric'></binding>
    </visual>
</toast>
"""


def register_app_id() -> bool:
    """Registra el nombre y el icono de las notificaciones (solo en Windows)."""
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{APP_ID}") as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "Finanzas")
            winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, str(ICON_PNG))
        return True
    except OSError:
        log.warning("No se ha podido registrar el AppUserModelID", exc_info=True)
        return False


class Notifier:
    """Muestra avisos en un hilo. ``fallback(title, body)`` se usa si falla win11toast."""

    def __init__(self, fallback: Callable[[str, str], None] | None = None, toaster: Callable | None = None):
        self.fallback = fallback
        self._toaster = toaster

    def _toast_fn(self):
        if self._toaster is not None:
            return self._toaster
        from win11toast import toast  # solo Windows

        return toast

    def show(self, title: str, body: str, on_click: Callable[[], None] | None = None) -> threading.Thread:
        t = threading.Thread(target=self._show, args=(title, body, on_click), daemon=True, name="finanzas-toast")
        t.start()
        return t

    def _show(self, title: str, body: str, on_click) -> None:
        log.info("Aviso: %s · %s", title, body)
        try:
            toast = self._toast_fn()
            toast(title, body, app_id=APP_ID, xml=_XML,
                  icon={"placement": "appLogoOverride", "src": ICON_PNG.as_uri()} if ICON_PNG.exists() else None,
                  on_click=(lambda _args: on_click()) if on_click else (lambda _args: None))
        except Exception:  # noqa: BLE001 - sin win11toast (u otro Windows): aviso de pystray
            log.info("win11toast no disponible; se usa el aviso de la bandeja", exc_info=True)
            if self.fallback is not None:
                try:
                    self.fallback(title, body)
                except Exception:  # noqa: BLE001
                    log.exception("No se ha podido mostrar el aviso")
