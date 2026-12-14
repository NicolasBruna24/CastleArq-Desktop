#!/usr/bin/env bash
# Genera desktop-dependencies.tar.gz (contenido de site-packages de
# desktop-env: pip, setuptools, pytest, pytest-qt, pluggy, iniconfig,
# Pygments, typing-extensions y packaging; SIN PySide6/shiboken6, que se
# obtienen de PyPI en tiempo de instalación).
#
# Modos:
#   --normalize CERTIFICADO   Reempaqueta de forma determinista un
#                             desktop-dependencies.tar.gz ya acreditado.
#                             Verificado: reproduce el hash histórico
#                             7064f553… byte a byte.
#   --from-wheels DIR         Construye el contenido desde wheels oficiales
#                             exactos descargados de PyPI (red requerida;
#                             versiones fijadas en requirements-insumos.txt).
#                             El resultado es equivalente en contenido; el
#                             hash puede diferir del histórico.
#
# Uso: construction/construir-dependencias.sh SALIDA.tar.gz MODO ARGUMENTO
set -euo pipefail
umask 022
salida=${1:?Indica el archivo .tar.gz de destino}
modo=${2:?Usa --normalize CERTIFICADO o --from-wheels DIR}
argumento=${3:?Falta el argumento del modo}
python=$(command -v python3.14 || command -v python3)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
staging="$tmp/staging"
mkdir -p "$staging"

case "$modo" in
    --normalize)
        "$python" - "$argumento" "$staging" <<'PY'
import sys, tarfile
with tarfile.open(sys.argv[1], "r:gz") as tar:
    tar.extractall(sys.argv[2], filter="data")
PY
        ;;
    --from-wheels)
        "$python" - "$argumento" "$staging" <<'PY'
import sys
from pathlib import Path
from zipfile import ZipFile

esperados = {
    "pip-26.1.2-py3-none-any.whl",
    "setuptools-84.2.1-py3-none-any.whl",
    "pytest-9.1.1-py3-none-any.whl",
    "pytest_qt-4.5.0-py3-none-any.whl",
    "pluggy-1.7.0-py3-none-any.whl",
    "iniconfig-2.3.1-py3-none-any.whl",
    "pygments-2.21.0-py3-none-any.whl",
    "typing_extensions-4.16.0-py3-none-any.whl",
    "packaging-26.3-py3-none-any.whl",
}
directorio = Path(sys.argv[1])
staging = Path(sys.argv[2])
presentes = {p.name for p in directorio.glob("*.whl")}
faltantes = sorted(esperados - presentes)
if faltantes:
    raise SystemExit(f"Faltan wheels oficiales en {directorio}: {faltantes}")
for nombre in sorted(esperados):
    with ZipFile(directorio / nombre) as wheel:
        wheel.extractall(staging)
PY
        ;;
    *)
        printf 'Modo desconocido: %s\n' "$modo" >&2
        exit 2
        ;;
esac

# Un entorno de solo construcciones/pruebas no puede contener Qt redistribuido.
if find "$staging" -maxdepth 1 \( -iname 'PySide6*' -o -iname 'shiboken6*' \) | grep -q .; then
    printf 'El contenido contiene PySide6/shiboken6; canal de obtención no autorizado.\n' >&2
    exit 1
fi

tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner \
    --format=gnu --mode='u+rwX,go+rX,go-w' \
    -C "$staging" -cf "$tmp/desktop-dependencies.tar" .
gzip -n -c "$tmp/desktop-dependencies.tar" > "$salida"
sha256sum "$salida"
