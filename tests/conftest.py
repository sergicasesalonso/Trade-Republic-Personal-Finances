"""Los tests nunca tocan la carpeta de datos real del usuario."""

import os
import tempfile

os.environ.setdefault("FINANZAS_DATA_DIR", tempfile.mkdtemp(prefix="finanzas-tests-"))
