#!/usr/bin/env bash
# Reconstruye los entornos privados (core-env, desktop-env) de una extracción
# del paquete o, pasando un WORKDIR independiente, desde el árbol del
# repositorio sin modificar el árbol fuente.
#
# Uso: rebuild-audited.sh INSUMOS [base|openvino] WHEELS_QT [WORKDIR]
#   INSUMOS   Directorio con castlearq-0.10.0-py3-none-any.whl,
#             desktop-dependencies.tar.gz y (opcional --openvino)
#             openvino-python.tar.gz verificados.
#   WHEELS_QT Directorio con los wheels oficiales exactos de PySide6/shiboken6.
#   WORKDIR   Opcional. Si se omite, se construye en el directorio que
#             contiene este guion (contrato del instalador: extracción vacía).
set -euo pipefail
umask 077
root=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
inputs=$(realpath "${1:?Usa la ruta de artifacts de la entrega verificada}")
mode="${2:-base}"
qt_wheels=$(realpath "${3:?Usa el directorio con los wheels verificados de PySide6/shiboken6}")
workdir=${4:-$root}
workdir=$(realpath -m -- "$workdir")

# En el repositorio el sellador vive en packaging/; el instalador lo copia a
# tools/ de la aplicación. La construcción siempre lo invoca como
# tools/seal_core.py para que su ROOT coincida con el directorio de trabajo.
seal_source=""
if [[ -f "$root/packaging/seal_core.py" ]]; then
    seal_source="$root/packaging/seal_core.py"
elif [[ -f "$root/tools/seal_core.py" ]]; then
    seal_source="$root/tools/seal_core.py"
else
    printf 'No se encontró seal_core.py en packaging/ ni en tools/.\n' >&2
    exit 2
fi

cd "$root"
unset PYTHONHOME PYTHONPATH LD_LIBRARY_PATH LD_PRELOAD
export PIP_CONFIG_FILE=/dev/null SOURCE_DATE_EPOCH=315532800

if [[ "$workdir" != "$root" ]]; then
    if [[ -e "$workdir" ]] && [[ -n "$(ls -A "$workdir" 2>/dev/null)" ]]; then
        printf 'El WORKDIR debe estar vacío o no existir: %s\n' "$workdir" >&2
        exit 2
    fi
    mkdir -p "$workdir/tools"
    cp -a -- "$root/README.md" "$root/pyproject.toml" "$root/src" "$workdir/"
    cp -a -- "$seal_source" "$workdir/tools/seal_core.py"
else
    for directory in core-env desktop-env artifacts evidence; do
        if [[ -e "$directory" || -L "$directory" ]]; then
            printf 'Extrae la fuente en un directorio vacío antes de reconstruir: %s\n' "$directory" >&2
            exit 2
        fi
    done
    if [[ ! -f tools/seal_core.py ]]; then
        mkdir -p tools
        cp -a -- "$seal_source" tools/seal_core.py
    fi
fi
cd "$workdir"

wheel=castlearq-0.10.0-py3-none-any.whl
digest=15e1098052f267a22981df2b3609958691cc04cdb0169574e717364327f622d7
shiboken_whl=shiboken6-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl
shiboken_sha=3bde565bb0890044b5c7f63808adddede5abc241e9395a2bfed61919884d6240
pyside_whl=pyside6_essentials-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl
pyside_sha=16f4b5e41daf49235ae048458243da9efe5f3d8040f9cc5aa454ce69893d3bd9

printf '%s  %s\n%s  %s\n%s  %s\n' \
  "$digest" "$inputs/$wheel" \
  "$shiboken_sha" "$qt_wheels/$shiboken_whl" \
  "$pyside_sha" "$qt_wheels/$pyside_whl" | sha256sum --check --strict

mkdir -p artifacts evidence
cp -- "$inputs/$wheel" "artifacts/$wheel"
python3.14 -m venv --without-pip core-env
python3.14 -m venv --without-pip desktop-env
site=desktop-env/lib/python3.14/site-packages
tar -xzf "$inputs/desktop-dependencies.tar.gz" -C "$site"
core_site=core-env/lib/python3.14/site-packages
cp -a "$site"/{pip,pip-*.dist-info} "$core_site/"
if [[ "$mode" == openvino ]]; then
    tar -xzf "$inputs/openvino-python.tar.gz" -C "$core_site"
fi
core-env/bin/python -I -B -m pip install --no-cache-dir --no-index --no-deps --no-compile "artifacts/$wheel"
printf '%s\n' 6c7b5fc0aaa42c4fcfe4ec4344efec3cf9351a79 > evidence/core-base.txt
printf '%s\n' 24741f82ee724f0f0ba82187e9d968293caa5c67 > evidence/core-commit.txt
printf '%s\n' 80e068cbdd99cc5f9b702e36e57729b4b4680837 > evidence/core-tree.txt
seal_args=()
if [[ "$mode" == openvino ]]; then seal_args+=(--openvino); fi
seal=$(python3.14 -I -B tools/seal_core.py "${seal_args[@]}")
sed -i -E "s/^CANDIDATE_SEAL = [^[:space:]]+/CANDIDATE_SEAL = \"$seal\"/" src/castlearq_desktop/core/private_core.py

desktop-env/bin/python -I -B -m pip install --no-cache-dir --no-index --no-deps --no-compile \
    "$qt_wheels/$shiboken_whl" "$qt_wheels/$pyside_whl"
desktop-env/bin/python -I -B -m pip wheel --no-cache-dir --no-index --no-deps --no-build-isolation \
    --wheel-dir "artifacts" .
desktop-env/bin/python -I -B -m pip install --no-cache-dir --no-index --no-deps --no-compile artifacts/castlearq_desktop-*.whl
desktop-env/bin/python -I -B -c '
from pathlib import Path
from castlearq_desktop.core.private_core import CANDIDATE_SEAL, verify_candidate
verify_candidate("core-pin.json", CANDIDATE_SEAL, str(Path.cwd() / "core-env/bin/python"))
'
core-env/bin/python -I -B -m pip check
desktop-env/bin/python -I -B -m pip check
core-env/bin/python -I -B -m castlearq.main --version
