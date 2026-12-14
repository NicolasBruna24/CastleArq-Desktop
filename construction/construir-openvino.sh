#!/usr/bin/env bash
# Genera openvino-python.tar.gz (contenido de site-packages de core-env para
# el conjunto opcional OpenVINO: openvino 2026.4.1, openvino-genai
# 2026.4.1.0, openvino-tokenizers 2026.4.1.0, openvino-telemetry 2025.2.0,
# numpy 2.5.5 y packaging 26.3, con tag cp314-manylinux x86_64).
#
# Modos:
#   --normalize CERTIFICADO   Reempaqueta de forma determinista un
#                             openvino-python.tar.gz ya acreditado. El
#                             histórico 4476d8a4… NO era determinista
#                             (propietario y fechas reales); el resultado
#                             normalizado es equivalente en contenido con un
#                             hash nuevo (verificado con diff -r).
#   --from-wheels DIR         Construye el contenido desde los wheels
#                             oficiales exactos de PyPI (red requerida;
#                             versiones y hashes en requirements-openvino.txt).
#                             Equivalente en contenido; hash nuevo.
#
# Uso: construction/construir-openvino.sh SALIDA.tar.gz MODO ARGUMENTO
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

directorio = Path(sys.argv[1])
staging = Path(sys.argv[2])
esperados = {
    "openvino-2026.4.1-22982-cp314-cp314-manylinux_2_28_x86_64.whl",
    "openvino_genai-2026.4.1.0-2636-cp314-cp314-manylinux_2_28_x86_64.whl",
    "openvino_tokenizers-2026.4.1.0-py3-none-manylinux_2_28_x86_64.whl",
    "openvino_telemetry-2025.2.0-py3-none-any.whl",
    "numpy-2.5.5-cp314-cp314-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
    "packaging-26.3-py3-none-any.whl",
}

presentes = {wheel.name for wheel in directorio.glob("*.whl")}
if presentes != esperados:
    raise SystemExit(
        f"Wheels OpenVINO incorrectos: faltan {sorted(esperados - presentes)}, "
        f"sobran {sorted(presentes - esperados)}"
    )
for nombre in sorted(esperados):
    wheel = directorio / nombre
    with ZipFile(wheel) as zf:
        zf.extractall(staging)
PY
        ;;
    *)
        printf 'Modo desconocido: %s\n' "$modo" >&2
        exit 2
        ;;
esac

tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner \
    --format=gnu --mode='u+rwX,go+rX,go-w' \
    -C "$staging" -cf "$tmp/openvino-python.tar" .
gzip -n -c "$tmp/openvino-python.tar" > "$salida"
sha256sum "$salida"
