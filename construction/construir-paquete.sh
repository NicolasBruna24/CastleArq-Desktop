#!/usr/bin/env bash
# Ensambla el directorio de distribución
# castlearq-desktop-0.2.0-linux-x86_64/ y su .tar.gz determinista a
# partir del árbol del repositorio y de los insumos verificados.
#
# Insumos requeridos en --insumos DIR:
#   castlearq-0.10.0-py3-none-any.whl   (Core oficial, hash fijo)
#   desktop-dependencies.tar.gz         (deps de desktop-env, sin Qt)
#   openvino-python.tar.gz              (conjunto OpenVINO opcional)
# desktop-source.tar.gz se genera desde el árbol del repositorio con
# construction/construir-fuentes.sh (o se toma de DIR si ya está allí).
#
# El ícono se toma de src/castlearq_desktop/assets/castlearq-icon-dark.svg
# y se verifica contra el hash acreditado.
#
# Uso: construction/construir-paquete.sh DIRECTORIO_SALIDA --insumos DIR
#      [--nombre castlearq-desktop-0.2.0-linux-x86_64] [--insumos-reconstruidos]
#
# Produce DIRECTORIO_SALIDA/NOMBRE/ y DIRECTORIO_SALIDA/NOMBRE.tar.gz
# (empaquetado determinista idéntico al de validation/reempacar.sh).
# --insumos-reconstruidos admite bundles derivados de wheels con hash
# verificado en CI. El wheel Core y el icono se comprueban en ambos modos.
set -euo pipefail
umask 022

salida=${1:?Indica el directorio de salida}
shift
insumos=""
nombre=castlearq-desktop-0.2.0-linux-x86_64
verificar_acreditados=1
while [ $# -gt 0 ]; do
    case "$1" in
        --insumos) insumos=${2:?Falta el directorio de insumos}; shift 2 ;;
        --nombre) nombre=${2:?Falta el nombre}; shift 2 ;;
        --insumos-reconstruidos) verificar_acreditados=0; shift ;;
        *) printf 'Argumento desconocido: %s\n' "$1" >&2; exit 2 ;;
    esac
done
[ -n "$insumos" ] || { printf 'Falta --insumos DIR\n' >&2; exit 2; }

repo=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
insumos=$(cd -- "$insumos" && pwd -P)
mkdir -p "$salida"
salida=$(cd -- "$salida" && pwd -P)
release="$salida/$nombre"

wheel_core="castlearq-0.10.0-py3-none-any.whl"
hash_core=15e1098052f267a22981df2b3609958691cc04cdb0169574e717364327f622d7
hash_deps=7064f5531ce321d7f9667b38869f42b4ba522f38c6c6a0139dd2b295ab429804
hash_openvino=3796196af44f2906e27a7ee513e58b4e84b8fa06290ac8f95fbc11ff810b6fde
hash_icono=de67d636f839b191e3007c3ad696c251f9a9a9b7bb80ae1ef9b31b7d0338c231

verifica() { # archivo hash_esperado etiqueta
    obtenido=$(sha256sum "$1" | cut -d' ' -f1)
    if [ "$obtenido" != "$2" ]; then
        printf 'Hash incorrecto en %s (%s):\n  esperado %s\n  obtenido %s\n' \
            "$1" "$3" "$2" "$obtenido" >&2
        exit 1
    fi
}

for requerido in "$wheel_core" desktop-dependencies.tar.gz openvino-python.tar.gz; do
    [ -f "$insumos/$requerido" ] || { printf 'Falta el insumo %s\n' "$insumos/$requerido" >&2; exit 1; }
done
verifica "$insumos/$wheel_core" "$hash_core" "Core oficial 0.10.0"
if [ "$verificar_acreditados" = 1 ]; then
    verifica "$insumos/desktop-dependencies.tar.gz" "$hash_deps" "desktop-dependencies"
    verifica "$insumos/openvino-python.tar.gz" "$hash_openvino" "openvino-python"
fi

[ ! -e "$release" ] || { printf 'El directorio ya existe: %s\n' "$release" >&2; exit 1; }
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT

mkdir -p "$release/inputs" "$release/licencias" "$release/packaging"
cp "$repo/paquete/README.md" "$release/README.md"
cp "$repo/paquete/REQUISITOS.md" "$release/REQUISITOS.md"
cp "$repo/install.sh" "$release/install.sh"
cp -R "$repo/licencias/." "$release/licencias/"
cp "$repo/packaging/install.py" "$repo/packaging/launch.sh" \
   "$repo/packaging/rebuild-audited.sh" "$repo/packaging/seal_core.py" \
   "$release/packaging/"
cp "$repo/src/castlearq_desktop/assets/castlearq-icon-dark.svg" "$release/inputs/"
verifica "$release/inputs/castlearq-icon-dark.svg" "$hash_icono" "ícono"
cp "$insumos/$wheel_core" "$insumos/desktop-dependencies.tar.gz" \
   "$insumos/openvino-python.tar.gz" "$release/inputs/"
if [ -f "$insumos/desktop-source.tar.gz" ]; then
    cp "$insumos/desktop-source.tar.gz" "$release/inputs/"
else
    "$repo/construction/construir-fuentes.sh" "$tmp/desktop-source.tar.gz" >/dev/null
    cp "$tmp/desktop-source.tar.gz" "$release/inputs/"
fi

(cd "$release" && find . -type f ! -name SHA256SUMS -printf '%P\n' \
    | LC_ALL=C sort | xargs -d '\n' sha256sum > SHA256SUMS)
(cd "$release" && sha256sum --check --strict --quiet SHA256SUMS)

"$repo/validation/reempacar.sh" "$salida" "$salida/$nombre.tar.gz" "$nombre"
sha256sum "$salida/$nombre.tar.gz"
printf 'Paquete listo: %s (%s bytes)\n' "$salida/$nombre.tar.gz" \
    "$(stat -c %s "$salida/$nombre.tar.gz")"
