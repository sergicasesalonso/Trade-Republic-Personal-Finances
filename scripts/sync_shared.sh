#!/usr/bin/env bash
# Copia shared/categories.json dentro del paquete Swift (SPM no puede leer
# ficheros fuera del paquete). Con --check solo comprueba que la copia está al día.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
src="$root/shared/categories.json"
dst="$root/apple/FinanzasKit/Sources/FinanceCore/Resources/categories.json"

if [[ "${1:-}" == "--check" ]]; then
  if cmp -s "$src" "$dst"; then
    echo "OK: la copia de categories.json está al día."
  else
    echo "La copia de categories.json en FinanzasKit no coincide con shared/categories.json." >&2
    echo "Ejecuta scripts/sync_shared.sh y haz commit del resultado." >&2
    exit 1
  fi
  exit 0
fi

mkdir -p "$(dirname "$dst")"
cp "$src" "$dst"
echo "Copiado: $dst"
