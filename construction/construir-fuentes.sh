#!/usr/bin/env bash
# Genera desktop-source.tar.gz de forma determinista desde el árbol del
# repositorio (README.md, pyproject.toml y src/). No requiere red.
#
# El empaquetado normaliza orden (nombre), propietario (0/0), fechas
# (epoch) y permisos (u+rwX,go+rX,go-w), por lo que el mismo árbol fuente
# produce siempre el mismo archivo.
#
# Uso: construction/construir-fuentes.sh DIRECTORIO_SALIDA.tar.gz
set -euo pipefail
umask 022
salida=${1:?Indica el archivo .tar.gz de destino}
repo=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner \
    --format=gnu --mode='u+rwX,go+rX,go-w' \
    -C "$repo" -cf "$tmp/desktop-source.tar" README.md pyproject.toml src
gzip -n -c "$tmp/desktop-source.tar" > "$salida"
sha256sum "$salida"
