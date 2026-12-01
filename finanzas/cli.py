"""Línea de comandos ``finanzas``.

    finanzas login            inicia sesión en Trade Republic (una vez)
    finanzas sync [--full]    descarga movimientos y cartera
    finanzas status           estado de la sesión y de la última sincronización
    finanzas logout           cierra la sesión y olvida teléfono y PIN
    finanzas demo             genera datos de ejemplo
    finanzas import FICHERO   importa un all_events.json de pytr sin conectarse
    finanzas agent            icono en la bandeja: sincroniza solo y abre el panel
    finanzas dashboard        abre el panel en una ventana
"""

import argparse
import sys
from datetime import datetime
from getpass import getpass
from pathlib import Path

from . import config, db, logs

EXIT_OK, EXIT_ERROR, EXIT_LOGIN_REQUIRED, EXIT_BUSY = 0, 1, 2, 3


def _session(creds=None):
    from .tr.session import TRSession

    return TRSession(creds)


def _when(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        return datetime.fromisoformat(iso).strftime("%d/%m/%Y %H:%M")
    except ValueError:
        return iso


# --- login / logout --------------------------------------------------------

def _ask_credentials():
    """Pide el teléfono y el PIN. Solo se guardan cuando Trade Republic los acepta."""
    from .tr import credentials

    print("Inicia sesión con tu cuenta de Trade Republic. El teléfono y el PIN se guardan "
          "en el almacén seguro del sistema.")
    phone = input("Teléfono (con prefijo, p. ej. +34600123456): ").strip()
    pin = getpass("PIN (no se muestra): ").strip()
    return credentials.Credentials(phone, pin)


def _remember(creds) -> None:
    from .tr import credentials

    try:
        credentials.save(creds.phone, creds.pin)
    except credentials.CredentialsError as e:
        print(f"{e}. Se usarán solo para esta sesión.")


def cmd_login(args) -> int:
    from .tr import credentials
    from .tr.session import ConnectionProblem, CredentialsRejected, LoginCancelled, LoginError, LoginExpired

    creds = None if args.cambiar else credentials.load()
    new_creds = creds is None
    if new_creds:
        creds = _ask_credentials()
        if not creds.phone or not creds.pin:
            print("Hacen falta el teléfono y el PIN.")
            return EXIT_ERROR
    else:
        print(f"Usando el teléfono guardado {credentials.mask_phone(creds.phone)}.")
    session = _session(creds)
    try:
        # Con credenciales nuevas no se reutiliza la sesión guardada: podría ser de otra cuenta.
        if not new_creds and session.resume():
            print("Ya tienes la sesión iniciada. Para sincronizar: finanzas sync")
            return EXIT_OK
        challenge = session.start_login()
        if challenge.needs_code:
            code = input("Código de tu app de autenticación: ").strip()
            session.submit_code(code)
        else:
            print("Confirma el acceso en la app de Trade Republic")

            def tick(remaining: float) -> None:
                print(f"\r  Esperando confirmación… {int(remaining):3d} s ", end="", flush=True)

            try:
                session.wait_for_confirmation(poll_cb=tick)
            finally:
                print()
    except (LoginCancelled, KeyboardInterrupt):
        print("Login cancelado.")
        return EXIT_ERROR
    except (TimeoutError, LoginExpired):
        print("No has confirmado el acceso a tiempo; vuelve a intentarlo.")
        return EXIT_LOGIN_REQUIRED
    except CredentialsRejected as e:
        print(e)
        print("Si el teléfono o el PIN no son correctos: finanzas login --cambiar")
        return EXIT_LOGIN_REQUIRED
    except LoginError as e:
        print(f"Trade Republic ha rechazado el login: {e}")
        return EXIT_LOGIN_REQUIRED
    except ConnectionProblem as e:
        print(e)
        return EXIT_ERROR
    if new_creds:
        _remember(creds)
    for notice in session.notices:
        print(notice)
    print("Sesión iniciada. Para sincronizar: finanzas sync")
    return EXIT_OK


def cmd_logout(args) -> int:
    _session().logout(forget_credentials=not args.mantener_credenciales)
    print("Sesión cerrada." + ("" if args.mantener_credenciales else " Teléfono y PIN olvidados."))
    return EXIT_OK


# --- sync / status ---------------------------------------------------------

def cmd_sync(args) -> int:
    from . import service

    last = {"msg": ""}

    def on_status(message: str) -> None:
        if message and message != last["msg"]:
            last["msg"] = message
            print(message, flush=True)

    result = service.run_sync(full=args.full, on_status=on_status)
    if result.status == service.OK:
        print(f"Base de datos: {config.DB_PATH}")
        return EXIT_OK
    if result.status == service.LOGIN_REQUIRED:
        return EXIT_LOGIN_REQUIRED
    if result.status == service.BUSY:
        return EXIT_BUSY
    return EXIT_ERROR


def cmd_status(args) -> int:
    from . import service
    from .tr import credentials

    st = service.sync_status()
    creds = credentials.load()
    count = 0
    if config.DB_PATH.exists():
        with db.connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    print(f"Carpeta de datos:      {config.DATA_DIR}")
    print(f"Base de datos:         {config.DB_PATH} ({count} movimientos)")
    print(f"Teléfono guardado:     {credentials.mask_phone(creds.phone) if creds else 'no'}")
    print(f"Sesión guardada:       {'sí' if st['has_session'] else 'no (inicia sesión con «finanzas login»)'}")
    print(f"Sincronizando ahora:   {'sí' if st['running'] else 'no'}")
    last, last_ok = st["last"], st["last_ok"]
    if last:
        print(f"Última sincronización: {_when(last['finished_at'])} · {last['status']}"
              + (f" · {last['message']}" if last["message"] else ""))
    else:
        print("Última sincronización: nunca")
    if last_ok and last and last_ok["id"] != last["id"]:
        print(f"Última correcta:       {_when(last_ok['finished_at'])} · {last_ok['new']} nuevos")
    return EXIT_OK


# --- datos sin conexión ----------------------------------------------------

def cmd_demo(args) -> int:
    from .demo import build_demo

    build_demo()
    return EXIT_OK


def cmd_import(args) -> int:
    from .importer import load_events

    path = Path(args.fichero)
    if not path.is_file():
        print(f"No existe {path}.")
        return EXIT_ERROR
    rows = load_events(path)
    with db.connect() as conn:
        new, updated = db.upsert_transactions(conn, rows)
    print(f"Movimientos: {new} nuevos, {updated} actualizados. Base de datos: {config.DB_PATH}")
    return EXIT_OK


# --- App de escritorio -----------------------------------------------------

def cmd_agent(args) -> int:
    from .agent.app import main as agent_main

    return agent_main(["--background"] if args.background else [])


def cmd_dashboard(args) -> int:
    from .agent.dashboard import main as dashboard_main

    return dashboard_main()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="finanzas", description="Finanzas personales con Trade Republic.",
        epilog="Tus datos se guardan en " + str(config.DATA_DIR))
    sub = parser.add_subparsers(dest="command", metavar="orden", required=True)

    p = sub.add_parser("login", help="iniciar sesión en Trade Republic",
                       description="Inicia sesión. Trade Republic te pedirá confirmar el acceso en la app del móvil.")
    p.add_argument("--cambiar", action="store_true", help="volver a pedir el teléfono y el PIN")
    p.set_defaults(func=cmd_login)

    p = sub.add_parser("logout", help="cerrar la sesión y olvidar teléfono y PIN")
    p.add_argument("--mantener-credenciales", action="store_true", help="cerrar la sesión pero recordar teléfono y PIN")
    p.set_defaults(func=cmd_logout)

    p = sub.add_parser("sync", help="descargar movimientos y cartera",
                       description="Descarga los movimientos nuevos y la cartera. No inicia sesión: "
                                   "si la sesión ha caducado, ejecuta «finanzas login».")
    p.add_argument("--full", action="store_true", help="descargar todo el historial, no solo lo nuevo")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("status", help="estado de la sesión y de la última sincronización")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("demo", help="generar datos de ejemplo (sin cuenta)")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("import", help="importar un all_events.json de pytr sin conectarse")
    p.add_argument("fichero", help="ruta al all_events.json")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("agent", help="icono en la bandeja que sincroniza solo y abre el panel",
                       description="Arranca Finanzas en la bandeja del sistema: sincroniza en segundo plano, "
                                   "avisa si hay que confirmar el acceso y abre el panel en una ventana.")
    p.add_argument("--background", action="store_true", help="no abrir la ventana al arrancar")
    p.set_defaults(func=cmd_agent)

    p = sub.add_parser("dashboard", help="abrir el panel en una ventana (sin la bandeja)")
    p.set_defaults(func=cmd_dashboard)
    return parser


def configure_streams(streams=None) -> None:
    """Salida en UTF-8 cuando no es una consola (p. ej. ``finanzas status | more`` en
    Windows, que si no usaría la página de códigos ANSI y rompería las tildes)."""
    for stream in streams or (sys.stdout, sys.stderr):
        if stream is None or not hasattr(stream, "reconfigure"):
            continue  # pythonw no tiene consola
        try:
            is_tty = stream.isatty()
        except (ValueError, OSError):
            is_tty = False
        try:
            if is_tty:
                stream.reconfigure(errors="replace")
            else:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def main(argv: list[str] | None = None) -> int:
    configure_streams()
    args = build_parser().parse_args(argv)
    if args.command not in ("agent", "dashboard"):  # esos configuran su propio fichero
        logs.setup("cli.log")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
