# Licencias y avisos de distribución — CastleArq Desktop 0.2.0

Este documento clasifica los componentes empleados por **CastleArq Desktop 0.2.0** según su canal efectivo de distribución u obtención. Los textos íntegros de referencia incluidos en esta carpeta son `Apache-2.0`, `LGPL-3`, `GPL-2` y `GPL-3`.

> **Nota de alcance:** Esta documentación recoge hechos técnicos verificables sobre los artefactos incluidos y descargados, así como las obligaciones de licencia identificadas en la documentación oficial de cada proveedor. No constituye asesoramiento jurídico ni una declaración de cumplimiento jurídico definitivo.

## 1. Componentes redistribuidos por CastleArq en este paquete

- **CastleArq Desktop `0.2.0` y recursos gráficos propios** (`inputs/desktop-source.tar.gz`, `inputs/castlearq-icon-dark.svg`, guiones de `packaging/` e `install.sh`): distribuidos bajo **Apache License 2.0** (`licencias/Apache-2.0`). El archivo `inputs/desktop-source.tar.gz` entrega el código fuente completo correspondiente a la versión `0.2.0`.
- **CastleArq Core `0.10.0`** (`inputs/castlearq-0.10.0-py3-none-any.whl`, SHA-256 `15e1098052f267a22981df2b3609958691cc04cdb0169574e717364327f622d7`): wheel oficial publicado en PyPI bajo **Apache License 2.0**, con su archivo `LICENSE` conservado en `.dist-info` y código fuente público en el tag `v0.10.0` (commit `24741f82ee724f0f0ba82187e9d968293caa5c67`).
- **Auxiliares Python de construcción, instalación y pruebas** (`inputs/desktop-dependencies.tar.gz`, exclusivamente Python puro sin binarios nativos ni bibliotecas Qt): `packaging 26.3` (`Apache-2.0 OR BSD-2-Clause`), `pip 26.1.2` (`MIT`, con avisos de vendorización), `setuptools 84.2.1` (`MIT`), `pytest 9.1.1` (`MIT`), `pytest-qt 4.5.0` (`MIT`, conector Python de pruebas sin binarios Qt), `pluggy 1.7.0` (`MIT`), `iniconfig 2.3.1` (`MIT`), `Pygments 2.21.0` (`BSD-2-Clause`) y `typing-extensions 4.16.0` (`PSF-2.0`). Todos conservan sus textos de licencia originales bajo `.dist-info`.
- **Perfil opcional OpenVINO** (`inputs/openvino-python.tar.gz`, instalado únicamente cuando el usuario solicita `--openvino`): `OpenVINO 2026.4.1`, `OpenVINO GenAI 2026.4.1.0`, `OpenVINO Tokenizers 2026.4.1.0` y `OpenVINO Telemetry 2025.2.0` bajo **Apache License 2.0** (conservando `LICENSE` y `licensing/*-third-party-programs.txt` para runtime, oneDNN y oneTBB), junto con `NumPy 2.5.5` (`BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0`, con `LICENSE.txt` y avisos de componentes incluidos) y `packaging 26.3`. Referencia: https://github.com/openvinotoolkit/openvino/blob/master/LICENSE

## 2. Dependencias obtenidas directamente de sus proveedores en tiempo de instalación

Este paquete **no incluye wheels, bibliotecas compartidas (`libQt6*.so`, `libpyside6*.so`, `libshiboken6*.so`), plugins (`libqxcb.so`), módulos QML ni copias binarias de Qt, PySide6 o Shiboken6**, ni directa ni indirectamente dentro de archivos comprimidos.

Durante la instalación, `install.sh` / `packaging/install.py` obtiene directamente desde la infraestructura oficial de **PyPI** (`https://pypi.org` y `https://files.pythonhosted.org`) los artefactos oficiales exactos publicados por **The Qt Company**:

- **`shiboken6 6.12.0`** (`shiboken6-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl`, `279.268` B, SHA-256 `3bde565bb0890044b5c7f63808adddede5abc241e9395a2bfed61919884d6240`).
- **`PySide6-Essentials 6.12.0`** (`pyside6_essentials-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl`, `84.346.433` B, SHA-256 `16f4b5e41daf49235ae048458243da9efe5f3d8040f9cc5aa454ce69893d3bd9`).

Ambos paquetes declaran `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only` en sus metadatos oficiales.

**Obligaciones que continúan siendo aplicables al uso e integración de Qt for Python:**
- CastleArq Desktop utiliza `PySide6-Essentials` y `shiboken6` mediante importación dinámica estándar de Python y carga dinámica en tiempo de ejecución dentro del entorno virtual no sellado `app/desktop-env` (el sellado criptográfico de integridad de CastleArq cubre exclusivamente `app/core-env`, que no contiene Qt).
- El usuario conserva íntegra la libertad de inspeccionar, modificar o sustituir las bibliotecas dinámicas de `PySide6`, `shiboken6` y Qt dentro de su entorno `app/desktop-env` conforme a `LGPL-3.0` (`licencias/LGPL-3`).
- Se mantienen los avisos de atribución a Qt for Python y los textos completos `LGPL-3`, `GPL-2` y `GPL-3` en `licencias/`, así como la atribución visible en la interfaz (*Acerca de CastleArq*).
- Si en el futuro CastleArq distribuyera un formato offline o empaquetado (por ejemplo, AppImage, DEB, Flatpak o tarball autónomo) que vuelva a incorporar binarios de Qt/PySide6/Shiboken6, volverán a ser exigibles las obligaciones de redistribución binaria de la sección 4 de LGPLv3 (incluyendo avisos completos de terceros de Qt y provisión u oferta válida del código fuente correspondiente de Qt y PySide6).
- Referencias oficiales: https://doc.qt.io/qtforpython-6/licenses.html · https://www.qt.io/licensing/open-source-lgpl-obligations · Código fuente oficial upstream: https://code.qt.io/cgit/pyside/pyside-setup.git/ y https://download.qt.io/archive/qt/6.12/

## 3. Runtimes externos opcionales obtenidos por el usuario

- **`llama.cpp` build `b10666` (Vulkan x86_64)**: **no se redistribuye** en este paquete ni lo descarga automáticamente el instalador. Cuando el usuario desea habilitar inferencia GGUF local, proporciona el archivo oficial `llama-b10666-bin-ubuntu-vulkan-x64.tar.gz` publicado por `ggml-org` bajo licencia **MIT** mediante `--llama-archive`. El instalador exige el SHA-256 oficial exacto `50fe0c5ffe5d28a8b7c27b083e6f159592eb6d9554c234c434dac43f7bb42588` y conserva el archivo `LICENSE` incluido en el artefacto. Referencia: https://github.com/ggml-org/llama.cpp/blob/b10666/LICENSE

## 4. Componentes del sistema instalados por el usuario

- **Sistema operativo, intérprete y bibliotecas nativas**: Linux x86_64 (Ubuntu 26.10 en el perfil acreditado), CPython `3.14` (`PSF-2.0`), `glibc`, `libstdc++6`, `libgcc-s1`, `libgomp1`, OpenSSL 3, `libvulkan1`, controladores e ICDs Vulkan del sistema, servidor X11 y bibliotecas cliente X11/xcb/GL/EGL/Fontconfig/FreeType/D-Bus. Ninguno de estos componentes es redistribuido por CastleArq; pertenecen a la instalación del sistema del usuario y mantienen las licencias de sus respectivos proyectos.
