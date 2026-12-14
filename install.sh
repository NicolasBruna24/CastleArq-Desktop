#!/usr/bin/env bash
set -euo pipefail
bundle=$(cd -- "$(dirname -- "$0")" && pwd -P)
cd "$bundle"
sha256sum --check --strict --quiet SHA256SUMS
exec python3.14 -I -B "$bundle/packaging/install.py" "$@"
