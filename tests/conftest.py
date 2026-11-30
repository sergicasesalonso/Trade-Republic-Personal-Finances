"""Los tests nunca tocan la carpeta de datos, el almacén de credenciales ni la
sesión de pytr reales del usuario."""

import os
import tempfile

import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

os.environ.setdefault("FINANZAS_DATA_DIR", tempfile.mkdtemp(prefix="finanzas-tests-"))


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        try:
            del self.store[(service, username)]
        except KeyError:
            raise PasswordDeleteError(username) from None


_MEMORY = MemoryKeyring()
keyring.set_keyring(_MEMORY)


@pytest.fixture(autouse=True)
def _isolated_secrets(monkeypatch, tmp_path):
    """Keyring en memoria y vacío, y sin credenciales de pytr, en cada test."""
    _MEMORY.store.clear()
    keyring.set_keyring(_MEMORY)
    from finanzas.tr import credentials

    monkeypatch.setattr(credentials, "PYTR_CREDENTIALS_FILE", tmp_path / "pytr-credentials-no-existe")
    yield _MEMORY
