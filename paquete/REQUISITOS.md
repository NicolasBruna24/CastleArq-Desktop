# Requisitos y dependencias fijadas — CastleArq Desktop 0.2.0

## 1. Plataforma base del sistema (aportada por el usuario)

- Linux `x86_64`, Ubuntu `26.10`, `glibc` compatible con `manylinux_2_34_x86_64` y CPython `3.14` con `venv` (acreditado con CPython `3.14.8`).
- Herramientas estándar del sistema: `bash`, utilidades GNU (`tar`, `gzip`, `sha256sum`), `util-linux` (`flock`) y `ldd`. `desktop-file-validate` se ejecuta automáticamente si está instalado.
- Sesión gráfica X11 accesible (`DISPLAY` y autorización X11 válida) para el plugin `xcb` de Qt. En Ubuntu las bibliotecas dinámicas requeridas por `libqxcb.so` incluyen `libx11-6`, `libx11-xcb1`, `libxcb1`, `libxcb-cursor0`, `libxcb-icccm4`, `libxcb-util1`, `libxcb-image0`, `libxcb-keysyms1`, `libxcb-randr0`, `libxcb-render-util0`, `libxcb-shm0`, `libxcb-sync1`, `libxcb-xfixes0`, `libxcb-shape0`, `libxcb-xkb1`, `libxkbcommon0`, `libxkbcommon-x11-0`, `libgl1`, `libegl1`, GLib, D-Bus, Fontconfig y FreeType. El instalador comprueba el cierre dinámico de `libqxcb.so` con `ldd` antes de activar la instalación.
- Para inferencia GGUF con Vulkan mediante `llama.cpp`: cargador `libvulkan1`, al menos un manifiesto ICD Vulkan operativo en `/usr/share/vulkan/icd.d` o `/etc/vulkan/icd.d`, `libstdc++6`, `libgcc-s1`, `libgomp1` y OpenSSL 3 (`pciutils` recomendado para correlación de hardware).

## 2. Obtención externa verificada de Qt en tiempo de instalación

El paquete distribuido por CastleArq **no contiene binarios ni wheels de Qt, PySide6 o Shiboken6**. Durante la primera instalación se requiere:

- Conectividad HTTPS saliente hacia `https://pypi.org` y `https://files.pythonhosted.org` para comprobar disponibilidad y descargar exclusivamente:
  - `shiboken6-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl` (`279.268` B · SHA-256 `3bde565bb0890044b5c7f63808adddede5abc241e9395a2bfed61919884d6240`).
  - `pyside6_essentials-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl` (`84.346.433` B · SHA-256 `16f4b5e41daf49235ae048458243da9efe5f3d8040f9cc5aa454ce69893d3bd9`).
- Alternativamente, si el usuario ya descargó previamente esos dos wheels oficiales exactos desde PyPI, puede suministrarlos localmente con `./install.sh --qt-wheels-dir /ruta/a/wheels`.
- El instalador **no acepta automáticamente versiones nuevas**, etiquetas ABI/plataforma distintas ni archivos cuyo tamaño o SHA-256 difieran de los valores fijados. Los wheels verificados se conservan en `${XDG_CACHE_HOME:-$HOME/.cache}/castlearq-desktop/qt-wheels` para permitir la recuperación ante interrupciones sin repetir descargas innecesarias.

## 3. Componentes Python incluidos en el paquete

- **Entorno `core-env` (sellado)**: `castlearq 0.10.0` oficial (`15e1098052f267a22981df2b3609958691cc04cdb0169574e717364327f622d7`). Con `--openvino` incorpora el conjunto fijado `openvino 2026.4.1`, `openvino-genai 2026.4.1.0`, `openvino-tokenizers 2026.4.1.0`, `openvino-telemetry 2025.2.0`, `numpy 2.5.5` y `packaging 26.3`. El sello criptográfico `CANDIDATE_SEAL` se calcula localmente sobre la ruta instalada de `core-env`; dos rutas distintas producen sellos legítimos distintos.
- **Entorno `desktop-env` (no sellado)**: `castlearq-desktop 0.2.0` construido localmente desde `inputs/desktop-source.tar.gz`, `packaging 26.3`, auxiliares de construcción `pip 26.1.2` y `setuptools 84.2.1`, auxiliares de pruebas `pytest 9.1.1`, `pytest-qt 4.5.0`, `pluggy 1.7.0`, `iniconfig 2.3.1`, `Pygments 2.21.0` y `typing-extensions 4.16.0`, más `PySide6-Essentials 6.12.0` y `shiboken6 6.12.0` obtenidos de PyPI.

## 4. Espacio en disco y alcance acreditado

- Reserva al menos **1,5 GiB libres** para los entornos instalados y la caché de wheels Qt (`~81 MiB`), adicionales al tamaño del paquete y a los modelos que el usuario descargue o importe en el `ModelStore` (`${XDG_DATA_HOME:-$HOME/.local/share}/castlearq-desktop/models`).
- Alcance validado: Ubuntu `26.10` `x86_64`, CPython `3.14.8` y sesión gráfica X11 (`QT_QPA_PLATFORM=xcb`, alojada sobre XWayland en el equipo de validación). Quedan fuera del alcance acreditado Wayland nativo, otras distribuciones o arquitecturas, otros ABI de Python y la validación pendiente en un segundo equipo independiente.
- Registro de incidencias históricas:
  - `P4A-01`: clasificada como **NOT REPRODUCED** (riesgo residual documentado en el ciclo de vida de wrappers Qt; no bloquea la distribución inicial acotada a Linux/X11).
  - `P4A-02`: incidencia provisional de causa no confirmada (`SIGSEGV` aislado observado en `test_catalog_controller` durante pruebas previas).
