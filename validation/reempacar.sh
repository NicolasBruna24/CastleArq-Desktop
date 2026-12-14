#!/usr/bin/env bash
set -euo pipefail
release=${1:?Indica el directorio que contiene el candidato}
destination=${2:?Indica el archivo .tar.gz de destino}
name=${3:-castlearq-desktop-0.2.0-linux-x86_64}
(cd "$release/$name" && sha256sum --check --strict --quiet SHA256SUMS)
tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner --format=gnu \
    --mode='u+rwX,go+rX,go-w' -C "$release" -cf - "$name" | gzip -n > "$destination"
