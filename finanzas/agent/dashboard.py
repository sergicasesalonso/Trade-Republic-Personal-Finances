"""``finanzas dashboard``: abre el panel en una ventana, sin el icono de la bandeja.

Si el agente ya está en marcha, le pide que abra su ventana. Si no, arranca el
servidor, abre la ventana y lo cierra todo al cerrarla. Si la ventana nativa no
funciona, usa el navegador y espera a Ctrl+C.
"""

import logging
import webbrowser

from .. import logs
from . import instance, window
from .server import DashboardServer

log = logging.getLogger("finanzas.agent")


def main(argv: list[str] | None = None, server: DashboardServer | None = None,
         open_window=window.main, browser=webbrowser.open) -> int:
    logs.setup("panel.log")
    if instance.running() and instance.send("open"):
        print("Finanzas ya está abierto en la bandeja del sistema: abriendo su ventana.")
        return 0
    srv = server or DashboardServer()
    print("Abriendo el panel…", flush=True)
    try:
        if not srv.ensure():
            print(f"No se ha podido arrancar el panel. Detalles en {logs.log_dir() / 'dashboard.log'}")
            return 1
        url = srv.url + "/"
        try:
            code = open_window([url])
        except Exception:  # noqa: BLE001 - sin WebView2 u otro fallo: navegador
            log.exception("La ventana nativa ha fallado")
            code = 1
        if code != 0:
            browser(url)
            print(f"Panel abierto en el navegador: {url}\nPulsa Ctrl+C para cerrarlo.", flush=True)
            if srv.proc is not None:
                srv.proc.wait()
    except KeyboardInterrupt:
        pass
    finally:
        srv.stop()
    return 0
