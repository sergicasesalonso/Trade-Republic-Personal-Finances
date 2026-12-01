#!/usr/bin/env bash
# Copia shared/categories.json dentro del paquete Swift (SPM no puede leer
# ficheros fuera del paquete) y del paquete de Python (para instalarlo sin el
# repositorio). Con --check solo comprueba que las copias están al día.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
src="$root/shared/categories.json"
copies=(
  "$root/apple/FinanzasKit/Sources/FinanceCore/Resources/categories.json"
  "$root/finanzas/_shared/categories.json"
)

if [[ "${1:-}" == "--check" ]]; then
  stale=0
  for dst in "${copies[@]}"; do
    if ! cmp -s "$src" "$dst"; then
      echo "La copia ${dst#"$root"/} no coincide con shared/categories.json." >&2
      stale=1
    fi
  done
  if [[ $stale -ne 0 ]]; then
    echo "Ejecuta scripts/sync_shared.sh y haz commit del resultado." >&2
    exit 1
  fi
  echo "OK: las copias de categories.json están al día."
  exit 0
fi

for dst in "${copies[@]}"; do
  mkdir -p "$(dirname "$dst")"
  cp "$src" "$dst"
  echo "Copiado: $dst"
done
