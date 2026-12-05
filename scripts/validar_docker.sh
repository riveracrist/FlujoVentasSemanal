#!/usr/bin/env bash
# Uso: bash scripts/validar_docker.sh ../ventas 2026 28
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ $# -ne 3 ]]; then
  echo 'Uso: bash scripts/validar_docker.sh DIRECTORIO_EXCEL ANIO SEMANA' >&2
  exit 2
fi
entrada=$(realpath -- "$1")
anio=$2
semana=$3
python_local=${PYTHON_LOCAL:-.venv/bin/python}
docker info >/dev/null
validacion=$(mktemp -d "${TMPDIR:-/tmp}/ventas-docker-validacion.XXXXXX")
mkdir "$validacion/local" "$validacion/docker"
echo "Evidencia de validación: $validacion"
"$python_local" ejecutar_flujo.py --entrada "$entrada" --anio "$anio" --semana "$semana" --salida "$validacion/local"
docker build --tag flujo-ventas:local .
docker image inspect flujo-ventas:local --format '{{.Id}} {{.Config.User}}'
docker run --rm --read-only --network none --cap-drop ALL --security-opt no-new-privileges \
  --user "$(id -u):$(id -g)" --tmpfs /tmp:rw,noexec,nosuid,size=64m \
  --mount "type=bind,src=$entrada,dst=/datos,readonly" \
  --mount "type=bind,src=$validacion/docker,dst=/salida" \
  flujo-ventas:local --entrada /datos --anio "$anio" --semana "$semana" --salida /salida
"$python_local" - "$validacion" <<'PY'
import hashlib
import sys
from pathlib import Path
raiz = Path(sys.argv[1])
local = sorted((raiz / 'local').iterdir())
assert len(local) == 2, 'Se esperaban un JSON y un HTML locales'
assert {p.name for p in local} == {p.name for p in (raiz / 'docker').iterdir()}, 'Faltan resultados Docker'
for archivo in local:
    contenido = archivo.read_bytes()
    assert contenido == (raiz / 'docker' / archivo.name).read_bytes(), f'Diferencia en {archivo.name}'
    print(archivo.name, hashlib.sha256(contenido).hexdigest(), 'idéntico dentro y fuera de Docker')
PY
