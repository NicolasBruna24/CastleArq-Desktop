# Instalación — CastleArq Desktop 0.2.0

La instalación de usuario se realiza desde el paquete de distribución
`castlearq-desktop-0.2.0-linux-x86_64.tar.gz`, no desde el repositorio.

## 1. Instalación desde el paquete

```bash
sha256sum --check --strict castlearq-desktop-0.2.0-linux-x86_64.tar.gz.sha256
tar -xzf castlearq-desktop-0.2.0-linux-x86_64.tar.gz
cd castlearq-desktop-0.2.0-linux-x86_64
sha256sum --check --strict SHA256SUMS
./install.sh
"${XDG_BIN_HOME:-$HOME/.local/bin}/castlearq-desktop"
```

- Sin `sudo`; no se modifica APT ni el sistema.
- En la primera instalación se descargan desde PyPI, con verificación de
  tamaño, etiqueta ABI y SHA-256, `PySide6-Essentials 6.12.0` y
  `shiboken6 6.12.0` hacia `app/desktop-env`.
- Opción sin red con wheels previamente descargados:
  `./install.sh --qt-wheels-dir /ruta/a/wheels-qt-6.12.0`.
- Opcionales: `--openvino` (conjunto OpenVINO `2026.4.1` del paquete) y
  `--llama-archive` (artefacto oficial `llama.cpp b10666` Vulkan,
  descargado por el usuario y verificado por hash estricto).
  Obtén `llama-b10666-bin-ubuntu-vulkan-x64.tar.gz` de la
  [release oficial](https://github.com/ggml-org/llama.cpp/releases/tag/b10666)
  y pásalo con `./install.sh --llama-archive /ruta/al/archivo.tar.gz`.
- Desinstalación: `./install.sh --uninstall` conserva todos los datos del
  usuario (`ModelStore`, historial SQLite, `config.toml`, perfil GGUF).

## 2. Rutas XDG (resumen)

- Ejecutable: `${XDG_BIN_HOME:-$HOME/.local/bin}/castlearq-desktop`.
- Entornos privados: `${XDG_DATA_HOME:-$HOME/.local/share}/castlearq-desktop/app/{core-env,desktop-env}`.
- `ModelStore` unificado: `${XDG_DATA_HOME:-$HOME/.local/share}/castlearq-desktop/models`.
- Historial SQLite: `${XDG_DATA_HOME:-$HOME/.local/share}/castlearq-desktop/datos/castlearq-desktop/conversations.sqlite3`.
- Configuración y perfil GGUF: `${XDG_CONFIG_HOME:-$HOME/.config}/castlearq-desktop/`.
- Caché (wheels Qt verificados): `${XDG_CACHE_HOME:-$HOME/.cache}/castlearq-desktop`.

Documentación completa de instalación, requisitos y rutas:
`paquete/README.md` y `paquete/REQUISITOS.md`.

## 3. Alcance

Alcance acreditado: Linux `x86_64`, Ubuntu `26.10`, CPython `3.14.8`,
sesión gráfica X11 (`xcb`). No se declara soporte general para GPU,
Wayland nativo, otras distribuciones o arquitecturas no verificadas.
Consulta [P4A-01, P4A-02 y la validación pendiente en un segundo equipo](INCIDENCIAS.md).
