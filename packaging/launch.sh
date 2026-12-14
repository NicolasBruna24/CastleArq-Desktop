#!/usr/bin/env bash
set -euo pipefail
umask 077
app=$(cd -- "$(dirname -- "$0")" && pwd -P)
source "$app/ubicaciones.sh"

# The installer holds this same directory lock while constructing the app.
case "${1:-}" in
  --desinstalar) exec /usr/bin/env python3.14 -I -B "$app/install.py" --uninstall ;;
  --preparar-almacen) ;; # Internal, called with the installer's lock already held.
  *) exec 9<"$data"; flock --nonblock --conflict-exit-code 75 9 ;;
esac

if [[ "${1:-}" != --preparar-almacen ]] &&
   ! grep -q '"status": "active"' "$data/.instalador-castlearq-v1.json"; then
    printf '%s\n' 'Instalación incompleta. Ejecuta de nuevo el instalador.' >&2
    exit 2
fi

unset PYTHONPATH PYTHONHOME LD_PRELOAD LD_LIBRARY_PATH
unset QT_PLUGIN_PATH QT_QPA_PLATFORM_PLUGIN_PATH QML_IMPORT_PATH QML2_IMPORT_PATH
export XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}"
# Never inherit a development runtime, GPU override, or store/profile override.
for key in ${!CASTLEARQ_@}; do unset "$key"; done
export XDG_CONFIG_HOME="$config" XDG_DATA_HOME="$data/datos"
export XDG_CACHE_HOME="$cache" XDG_STATE_HOME="$state" TMPDIR="$state/tmp"
export CASTLEARQ_IDENTITY_REGISTRY_ROOT="$state/identity"
export CASTLEARQ_ACQUISITION_BINDINGS_ROOT="$state/bindings"
export CASTLEARQ_ADMITTED_MODELS_ROOT="$state/descriptions"
export CASTLEARQ_DESKTOP_PRIVATE_CORE_PYTHON="$app/core-env/bin/python"
export CASTLEARQ_DESKTOP_MODEL_HUB_PIN="$app/core-pin.json"
export CASTLEARQ_DESKTOP_AUTOSTART=1 PYTHONDONTWRITEBYTECODE=1
export CASTLEARQ_LLAMA_RUNTIME="$runtime"
export HOME="$state/home" QT_QPA_PLATFORM=xcb QT_X11_NO_MITSHM=1
cd "$app"
case "${1:-}" in
  '') exec "$app/desktop-env/bin/python" -I -B -m castlearq_desktop ;;
  --store-info|--preparar-almacen) exec "$app/core-env/bin/python" -I -B -m castlearq.main store --json ;;
  *) printf '%s\n' 'Uso: castlearq-desktop [--store-info|--desinstalar]' >&2; exit 2 ;;
esac
