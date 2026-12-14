# Licencias y redistribución — CastleArq Desktop 0.1.1 (adecuación previa a 0.2.0)

**Fecha:** 2026-12-14 · **Alcance:** candidato integrado `castlearq-desktop-0.1.1-linux-x86_64.tar.gz` (SHA-256 `e7e8f58eef3ea4a6b23eb4402f7ee4a707393a55e7426ebbfdfbd3fd6548b4c5`, **`86.627.262` B = `82,61 MiB`**, frente a los `179.471.428` B ≈ `171,2 MiB` del paquete anterior: reducción de `92.844.166` B / `88,54 MiB`, equivalente a `-51,73 %`).

> **Advertencia sobre alcance jurídico:** Este documento verifica con evidencia técnica y fuentes oficiales de cada proveedor qué artefactos redistribuye realmente CastleArq, cuáles obtiene directamente el usuario desde sus proveedores oficiales y qué obligaciones de licencia permanecen vigentes. **No constituye asesoramiento jurídico ni declara cumplimiento jurídico definitivo únicamente por haber retirado los wheels de Qt del paquete.** No se adquieren licencias comerciales.

El inventario detallado por componente, versión, categoría, licencia y hash SHA-256 se encuentra en [INVENTARIO-DEPENDENCIAS.tsv](INVENTARIO-DEPENDENCIAS.tsv).

---

## 1. Clasificación de componentes por canal efectivo

| Categoría | Componentes | ¿Incluido en el `.tar.gz` de CastleArq? | Ubicación / mecanismo |
| --- | --- | --- | --- |
| **1. Redistribuidos por CastleArq** | CastleArq Desktop `0.1.1` (código fuente completo + SVG + guiones), CastleArq Core `0.10.0` (wheel oficial PyPI), 9 auxiliares Python puros (`packaging`, `pip`, `setuptools`, `pytest`, `pytest-qt`, `pluggy`, `iniconfig`, `Pygments`, `typing-extensions`) y perfil opcional OpenVINO (`openvino 2026.4.1`, `openvino-genai 2026.4.1.0`, `openvino-tokenizers 2026.4.1.0`, `openvino-telemetry 2025.2.0`, `numpy 2.5.5`) | **Sí** | `inputs/desktop-source.tar.gz`, `inputs/castlearq-0.10.0-py3-none-any.whl`, `inputs/desktop-dependencies.tar.gz`, `inputs/openvino-python.tar.gz` |
| **2. Obtenidos directamente de sus proveedores en instalación** | `PySide6-Essentials 6.12.0` (`84.346.433` B) y `shiboken6 6.12.0` (`279.268` B), que contienen las bibliotecas Qt `6.12` (`libQt6*.so`, `libqxcb.so`, `libpyside6*.so`, `libshiboken6*.so`) | **No** (`0` entradas verificadas recursivamente sobre `3.933` miembros) | Descarga directa HTTPS por el instalador del usuario desde `pypi.org` / `files.pythonhosted.org` con versión exacta y SHA-256 fijado |
| **3. Runtimes externos opcionales** | `llama.cpp` build `b10666` Vulkan `x86_64` (`llama-b10666-bin-ubuntu-vulkan-x64.tar.gz`) | **No** | Obtenido por separado por el usuario desde la release oficial de `ggml-org` y verificado por SHA-256 (`--llama-archive`) |
| **4. Componentes instalados por el usuario (sistema)** | Ubuntu `26.10` `x86_64`, CPython `3.14.8`, `glibc`, `libstdc++6`, `libgcc-s1`, `libgomp1`, OpenSSL 3, `libvulkan1`, ICDs Vulkan, servidor X11 y bibliotecas `libxcb*`/`libx11*`/`libgl1`/`libegl1` | **No** | Aportados por el sistema operativo del usuario |

---

## 2. Análisis de obligaciones por categoría

### 2.1 Componentes redistribuidos por CastleArq

1. **CastleArq Desktop `0.1.1` y CastleArq Core `0.10.0` (`Apache-2.0`)**:
   - El paquete incluye `licencias/Apache-2.0` (`11.358` B), `licencias/AVISOS.md`, el código fuente íntegro de Desktop en `inputs/desktop-source.tar.gz` (`de6fc4fe4c80bdc0e88d7e636e911ea56171d4b3a1e03233a1a4405cdbe7af18`) y el wheel oficial inalterado de Core `0.10.0` (`15e1098052f267a22981df2b3609958691cc04cdb0169574e717364327f622d7`) con su archivo `LICENSE`.
2. **Auxiliares Python puros en `inputs/desktop-dependencies.tar.gz` (`7064f5531ce321d7f9667b38869f42b4ba522f38c6c6a0139dd2b295ab429804`, `3.703.526` B)**:
   - Contiene exclusivamente `1.501` entradas correspondientes a 9 distribuciones Python puras (`0` archivos `.so`/ELF): `packaging 26.3` (`Apache-2.0 OR BSD-2-Clause`), `pip 26.1.2` (`MIT`), `setuptools 84.2.1` (`MIT`), `pytest 9.1.1` (`MIT`), `pytest-qt 4.5.0` (`MIT`, conector Python sin código ni binarios de The Qt Company), `pluggy 1.7.0` (`MIT`), `iniconfig 2.3.1` (`MIT`), `Pygments 2.21.0` (`BSD-2-Clause`) y `typing-extensions 4.16.0` (`PSF-2.0`).
   - Cada distribución conserva sus archivos de licencia y avisos de vendorización dentro de su directorio `.dist-info`.
3. **Conjunto opcional OpenVINO en `inputs/openvino-python.tar.gz` (`4476d8a4d0aac61a502483fd1a3ce630af9b9c6560d71dca2f8fd376e8c1ea94`, `82.833.127` B)**:
   - Incluye `openvino 2026.4.1`, `openvino-genai 2026.4.1.0`, `openvino-tokenizers 2026.4.1.0`, `openvino-telemetry 2025.2.0` (`Apache-2.0`, con `LICENSE` y `licensing/runtime-third-party-programs.txt`, `onednn_third-party-programs.txt` y `onetbb_third-party-programs.txt`), `numpy 2.5.5` (`BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0`, con `LICENSE.txt` y avisos de componentes incluidos) y `packaging 26.3`.
   - Confirmada la ausencia total de archivos o bibliotecas Qt dentro de este archivo (`evidence/auditoria-sin-qt.json`).

### 2.2 Dependencias Qt obtenidas directamente de PyPI (`PySide6-Essentials 6.12.0` y `shiboken6 6.12.0`)

- **Cambio arquitectónico aplicado:** se eliminaron por completo las `2.709` entradas de `PySide6`, `shiboken6` y bibliotecas Qt 6.12 que antes formaban parte de `inputs/desktop-dependencies.tar.gz` (`evidence/auditoria-sin-qt.json`). CastleArq ya **no transmite ni redistribuye copias objeto ni binarios** de Qt, PySide6 ni Shiboken6 en su artefacto de distribución.
- **Mecanismo de obtención:** durante la ejecución de `./install.sh`, el equipo del usuario consulta los metadatos JSON oficiales de `https://pypi.org` y descarga directamente desde `https://files.pythonhosted.org` los dos wheels oficiales publicados por The Qt Company:
  - `shiboken6-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl` (`279.268` B · SHA-256 `3bde565bb0890044b5c7f63808adddede5abc241e9395a2bfed61919884d6240`).
  - `pyside6_essentials-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl` (`84.346.433` B · SHA-256 `16f4b5e41daf49235ae048458243da9efe5f3d8040f9cc5aa454ce69893d3bd9`).
- **Impacto sobre las obligaciones LGPL-3.0 / GPL (según texto oficial de GNU LGPLv3 y documentación oficial de Qt for Python `doc.qt.io/qtforpython-6/licenses.html` y `qt.io/licensing/open-source-lgpl-obligations`):**
  1. Al no distribuir CastleArq copias binarias ni código objeto de las bibliotecas cubiertas por LGPLv3 (sección 4: *"Conveying Combined Works"*), desaparece el hueco previo de redistribuir binarios `libQt6*.so` cuyos `.dist-info` upstream carecían de textos de licencia embebidos y sin hospedar un espejo propio del código fuente correspondiente de Qt 6.12 / PySide6 6.12.0.
  2. El código propio de CastleArq Desktop (`Apache-2.0`, compatible con `LGPL-3.0`) utiliza únicamente las interfaces públicas de `PySide6` mediante importación dinámica estándar en Python ("Application that uses the Library", sección 3/5 de LGPLv3).
  3. **Obligaciones que continúan siendo aplicables y cómo se preservan:**
     - **Libertad de sustitución y relinkeo dinámico en el entorno del usuario:** `app/desktop-env` **no está sellado** (`seal_core.py` sella únicamente `app/core-env`, que carece de dependencias Qt). Las bibliotecas `PySide6`, `shiboken6` y `libQt6*.so` permanecen como archivos dinámicos reemplazables por el usuario en su entorno virtual privado sin bloqueo técnico ni contractual.
     - **Atribución, textos de licencia y referencias upstream:** se conservan en el paquete los textos completos `licencias/LGPL-3`, `licencias/GPL-2`, `licencias/GPL-3` y `licencias/Apache-2.0`, la atribución expresa en `licencias/AVISOS.md` y en la ventana *Acerca de CastleArq*, y los enlaces oficiales al código fuente de The Qt Company (`code.qt.io/cgit/pyside/pyside-setup.git` y `download.qt.io/archive/qt/6.12/`).
     - **Ausencia de restricciones adicionales:** CastleArq no impone términos propietarios ni restricciones sobre ingeniería inversa o modificación de los módulos LGPL instalados en `desktop-env`.

### 2.3 Runtimes externos opcionales y componentes del sistema

- **`llama.cpp` `b10666` (`MIT`)**: no redistribuido; proporcionado opcionalmente por el usuario desde `ggml-org` (`50fe0c5ffe5d28a8b7c27b083e6f159592eb6d9554c234c434dac43f7bb42588`) conservando su `LICENSE`.
- **CPython `3.14` y bibliotecas nativas de Linux/X11/Vulkan**: aportadas por el sistema operativo del usuario; el instalador solo ejecuta comprobaciones dinámicas (`ldd`) sin copiar binarios del sistema.

---

## 3. Obligaciones y cautelas pendientes antes de publicación pública (0.2.0)

1. **Conservar avisos y atribuciones en el canal de publicación (GitHub / PyPI / notas de versión):** mantener visibles `licencias/AVISOS.md`, `Apache-2.0` y los avisos de terceros de OpenVINO/NumPy cuando se distribuya el tarball con `--openvino` incluido.
2. **Prohibición de reintroducir binarios Qt sin paquete completo de cumplimiento LGPLv3 sección 4:** si en el futuro se ofreciera un formato autónomo sin red (AppImage, Flatpak, `.deb`, instalador offline con wheels Qt precargados), volverán a ser obligatorios la entrega de todos los avisos específicos de terceros de Qt 6.12 y el suministro u oferta propia verificable del código fuente exacto (`Corresponding Source`) de Qt y PySide6 durante el plazo exigido por LGPLv3.
3. **Uso nominativo de marcas:** cualquier mención a Qt®, PySide®, Python®, Intel®, OpenVINO™ o Vulkan® en páginas de descarga debe mantenerse estrictamente descriptiva de compatibilidad técnica, sin sugerir patrocinio o afiliación oficial.
4. **Revisión formal previa a distribución pública:** la eliminación de binarios Qt resuelve el defecto técnico de redistribución detectado en la auditoría previa, pero la apertura pública de un canal oficial de descargas sigue sujeta a la revisión final del responsable del proyecto (y asesoría legal si el alcance de distribución cambia).
