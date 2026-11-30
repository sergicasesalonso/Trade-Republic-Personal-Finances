"""Teléfono y PIN de Trade Republic, guardados en el almacén seguro del sistema.

Se usa ``keyring`` (Administrador de credenciales en Windows, Llavero en macOS,
Secret Service en Linux). La primera vez se importan, una sola vez, de
``~/.pytr/credentials`` si existe (el fichero de pytr no se borra ni se modifica).
"""

import json
from dataclasses import dataclass
from pathlib import Path

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

SERVICE = "Finanzas Trade Republic"
_ENTRY = "credenciales"
_IMPORTED_MARKER = "importado-de-pytr"
PYTR_CREDENTIALS_FILE = Path.home() / ".pytr" / "credentials"


class CredentialsError(RuntimeError):
    """El almacén seguro del sistema no está disponible."""


@dataclass(frozen=True)
class Credentials:
    phone: str
    pin: str

    def __repr__(self) -> str:  # nunca mostrar el PIN en logs ni trazas
        return f"Credentials(phone={mask_phone(self.phone)!r}, pin='****')"


def mask_phone(phone: str) -> str:
    return phone[:3] + "*" * max(len(phone) - 5, 0) + phone[-2:] if len(phone) > 5 else "*" * len(phone)


def _get(key: str) -> str | None:
    try:
        return keyring.get_password(SERVICE, key)
    except KeyringError:
        return None


def save(phone: str, pin: str) -> Credentials:
    creds = Credentials(phone.strip(), pin.strip())
    if not creds.phone or not creds.pin:
        raise ValueError("Hacen falta el teléfono y el PIN.")
    try:
        keyring.set_password(SERVICE, _ENTRY, json.dumps({"phone": creds.phone, "pin": creds.pin}))
    except KeyringError as e:
        raise CredentialsError(f"No se pueden guardar las credenciales en el sistema: {e}") from e
    return creds


def _read_pytr_file(path: Path) -> Credentials | None:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    if len(lines) < 2 or not lines[0].strip() or not lines[1].strip():
        return None
    return Credentials(lines[0].strip(), lines[1].strip())


def import_from_pytr(path: Path | None = None) -> Credentials | None:
    """Copia al almacén seguro las credenciales de pytr, solo la primera vez."""
    if _get(_IMPORTED_MARKER):
        return None
    creds = _read_pytr_file(Path(path or PYTR_CREDENTIALS_FILE))
    if creds is None:
        return None
    try:
        save(creds.phone, creds.pin)
        keyring.set_password(SERVICE, _IMPORTED_MARKER, "1")
    except (CredentialsError, KeyringError):
        return None
    return creds


def load(pytr_file: Path | None = None) -> Credentials | None:
    """Credenciales guardadas (o importadas de pytr la primera vez); None si no hay."""
    raw = _get(_ENTRY)
    if raw:
        try:
            data = json.loads(raw)
            return Credentials(data["phone"], data["pin"])
        except (ValueError, KeyError, TypeError):
            pass
    return import_from_pytr(pytr_file)


def clear() -> None:
    """Olvida el teléfono y el PIN. No vuelve a importarlos de pytr."""
    try:
        keyring.delete_password(SERVICE, _ENTRY)
    except (PasswordDeleteError, KeyringError):
        pass
    try:
        keyring.set_password(SERVICE, _IMPORTED_MARKER, "1")
    except KeyringError:
        pass
