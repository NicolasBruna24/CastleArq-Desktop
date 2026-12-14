# CastleArq Desktop 0.2.0 para Linux x86_64

Paquete de distribución para Ubuntu `26.10` (`x86_64`), CPython `3.14` y sesión gráfica X11 mediante Qt `xcb`. Incluye **CastleArq Core `0.10.0`** oficial de PyPI (SHA-256 `15e1098052f267a22981df2b3609958691cc04cdb0169574e717364327f622d7`), almacenamiento unificado `ModelStore` bajo XDG, corrección de actualización de **Biblioteca** y configuración gráfica pública de **Chat GGUF general (Vulkan)**.

Este paquete **no redistribuye binarios ni wheels de Qt, PySide6 ni Shiboken6**. Durante la instalación, el instalador descarga directamente desde **PyPI** las versiones exactas `PySide6-Essentials 6.12.0` y `shiboken6 6.12.0`, verificando criptográficamente su tamaño, etiqueta ABI y SHA-256 antes de instalarlas en el entorno privado del usuario. No se utiliza `sudo` ni se modifica APT.

## 1. Instalar y abrir

Verifica el manifiesto interno del paquete extraído y ejecuta el instalador con tu cuenta de usuario (requiere conexión HTTPS a `pypi.org` y `files.pythonhosted.org` en la primera descarga de Qt):

```bash
sha256sum --check --strict SHA256SUMS
./install.sh
"${XDG_BIN_HOME:-$HOME/.local/bin}/castlearq-desktop"
```

Si ya descargaste previamente desde PyPI los dos wheels oficiales exactos (`shiboken6-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl` y `pyside6_essentials-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl`), puedes instalarlos sin acceso a red pasando `--qt-wheels-dir`:

```bash
./install.sh --qt-wheels-dir /ruta/a/wheels-qt-6.12.0
```

El instalador rechaza cualquier archivo alterado, incompleto, adicional o de versión/plataforma distinta.

El menú de aplicaciones registra **CastleArq Desktop**. Al abrirse, el lanzador inicia automáticamente Core `0.10.0` en `127.0.0.1:8000` (el puerto debe estar libre) bajo un bloqueo exclusivo de sesión.

## 2. Rutas XDG y almacenamiento unificado (`ModelStore`)

Los valores personalizados de variables `XDG_*`, si se definen, deben ser rutas absolutas:

- Ejecutable lanzador: `${XDG_BIN_HOME:-$HOME/.local/bin}/castlearq-desktop`.
- Acceso de escritorio: `${XDG_DATA_HOME:-$HOME/.local/share}/applications/castlearq-desktop.desktop`.
- Entornos privados: `${XDG_DATA_HOME:-$HOME/.local/share}/castlearq-desktop/app/{core-env,desktop-env}`.
- `ModelStore` unificado y escribible: `${XDG_DATA_HOME:-$HOME/.local/share}/castlearq-desktop/models`.
- Historial SQLite: `${XDG_DATA_HOME:-$HOME/.local/share}/castlearq-desktop/datos/castlearq-desktop/conversations.sqlite3`.
- Configuración TOML y perfil público GGUF: `${XDG_CONFIG_HOME:-$HOME/.config}/castlearq-desktop/` (`castlearq/config.toml` y `gguf-vulkan-profile.json`).
- Caché (incluidos los wheels Qt verificados en `qt-wheels/`): `${XDG_CACHE_HOME:-$HOME/.cache}/castlearq-desktop`.
- Estado y registros de Core: `${XDG_STATE_HOME:-$HOME/.local/state}/castlearq-desktop`.

Para consultar el `ModelStore` efectivo o apuntar a otra ruta absoluta escribible editando `[models].directory` en `castlearq/config.toml` (con Desktop cerrado):

```bash
"${XDG_BIN_HOME:-$HOME/.local/bin}/castlearq-desktop" --store-info
```

## 3. Runtimes opcionales y configuración pública de Chat GGUF (Vulkan)

- **OpenVINO (`--openvino`)**: instala en `core-env` el conjunto acreditado de OpenVINO `2026.4.1` y OpenVINO GenAI `2026.4.1.0` incluido en `inputs/openvino-python.tar.gz`.
- **`llama.cpp` Vulkan (`--llama-archive`)**: este paquete no incluye `llama.cpp`. Descarga por separado el artefacto oficial `llama-b10666-bin-ubuntu-vulkan-x64.tar.gz` desde la release `b10666` de `ggml-org` (https://github.com/ggml-org/llama.cpp/releases/expanded_assets/b10666). El instalador acepta exclusivamente el SHA-256 `50fe0c5ffe5d28a8b7c27b083e6f159592eb6d9554c234c434dac43f7bb42588` y verifica sus bibliotecas dinámicas con `ldd`:

```bash
./install.sh --openvino --llama-archive /ruta/llama-b10666-bin-ubuntu-vulkan-x64.tar.gz
```

Una vez instalado `llama.cpp`, abre **Hardware y runtimes** → sección **Chat GGUF general (Vulkan)** para detectar el runtime y los dispositivos Vulkan, seleccionar el dispositivo físico e ICD del sistema, verificar hashes, guardar el perfil público, activar el chat GGUF general y reiniciar Core desde el botón integrado sin necesidad de variables de entorno privadas. Sin runtimes opcionales, **Biblioteca**, importación local, historial y **Model Hub** permanecen operativos.

## 4. Recuperación, cambio de opciones y desinstalación

- **Recuperación tras error de red o interrupción**: vuelve a ejecutar `./install.sh` con las mismas opciones y rutas XDG. El registro transaccional limpia el directorio parcial `app/`, reutiliza los wheels ya verificados en caché y completa la instalación. Si deseas descartar una instalación pendiente, ejecuta `./install.sh --uninstall`.
- **Cambio de opciones de runtime o actualización**: cierra Desktop, desinstala primero el software administrado y vuelve a ejecutar `./install.sh` con las nuevas opciones.
- **Desinstalación conservando datos**:

```bash
"${XDG_BIN_HOME:-$HOME/.local/bin}/castlearq-desktop" --desinstalar
# O desde el paquete extraído:
./install.sh --uninstall
```

La desinstalación elimina exclusivamente `app/`, el lanzador y el archivo `.desktop`, conservando intactos el `ModelStore`, el historial de conversaciones, `config.toml`, el perfil GGUF, las preferencias, la caché y el estado.

Consulta [REQUISITOS.md](REQUISITOS.md) y [licencias/AVISOS.md](licencias/AVISOS.md).
