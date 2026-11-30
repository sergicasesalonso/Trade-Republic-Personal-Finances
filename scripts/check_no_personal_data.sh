#!/usr/bin/env bash
# Falla si el repositorio contiene ficheros con datos personales o credenciales.
set -euo pipefail
pattern='(^|/)(data/|\.pytr/|design/reference/|design/screenshots/)|\.(db|sqlite|sqlite3)$|(^|/)(all_events\.json|account_transactions\.[a-z]+|portfolio\.csv|credentials|cookies[^/]*\.txt|\.env|secrets\.toml)$'
if found=$(git ls-files | grep -E "$pattern"); then
  echo "Ficheros con posibles datos personales en el repositorio:" >&2
  echo "$found" >&2
  exit 1
fi
echo "OK: no hay datos personales en el repositorio."
