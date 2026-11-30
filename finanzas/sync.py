"""Alias de compatibilidad: ``python -m finanzas.sync`` equivale a ``finanzas sync``.

    python -m finanzas.sync                  # = finanzas sync
    python -m finanzas.sync --full           # = finanzas sync --full
    python -m finanzas.sync --solo-importar  # = finanzas import <carpeta de datos>/raw/all_events.json
    python -m finanzas.sync --demo           # = finanzas demo
"""

import argparse
import sys

from . import cli, config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sincroniza tus datos de Trade Republic (alias de «finanzas sync»).")
    parser.add_argument("--full", action="store_true", help="descargar todo el historial, no solo lo nuevo")
    parser.add_argument("--solo-importar", action="store_true",
                        help="no conectarse; reimportar el archivo local de movimientos")
    parser.add_argument("--demo", action="store_true", help="generar datos de ejemplo")
    args = parser.parse_args(argv)
    if args.demo:
        return cli.main(["demo"])
    if args.solo_importar:
        return cli.main(["import", str(config.EVENTS_FILE)])
    return cli.main(["sync"] + (["--full"] if args.full else []))


if __name__ == "__main__":
    sys.exit(main())
