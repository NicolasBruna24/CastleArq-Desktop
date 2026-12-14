# CastleArq Desktop 0.1.1 — Adecuación de redistribución Qt (obtención directa desde PyPI)

**Veredicto: PASS.** Se preparó y validó de extremo a extremo el candidato integrado de distribución `castlearq-desktop-0.1.1-linux-x86_64.tar.gz` eliminando por completo la redistribución de wheels, bibliotecas compartidas y binarios de Qt, PySide6 y Shiboken6 dentro del paquete distribuido por CastleArq, y obteniendo `PySide6-Essentials 6.12.0` y `shiboken6 6.12.0` directamente desde **PyPI** con versiones exactas y hashes SHA-256 fijados.

El producto mantiene congeladas sus funcionalidades en versión **`0.1.1`**, conservando **Core `0.10.0` oficial** sin cambios en `seal_core.py`, el **almacenamiento unificado `ModelStore` XDG**, la **corrección de actualización de Biblioteca** y el **recorrido público acreditado de Chat GGUF general (Vulkan)**. No se modificó la instalación permanente del equipo, no se ejecutaron cargas ni inferencias físicas y no se realizaron commits, cambios de versión ni publicaciones.

---

## 1. Estrategia de distribución e integración resultante

1. **Supresión total de binarios Qt en el paquete de CastleArq:**
   - Se retiraron las `2.709` entradas correspondientes a `PySide6`, `shiboken6`, las 80 bibliotecas `libQt6*.so`, `libqxcb.so`, plugins gráficos, módulos QML y traducciones que anteriormente viajaban dentro de `inputs/desktop-dependencies.tar.gz`.
   - Una auditoría recursiva automatizada ([auditoria-sin-qt.json](evidence/auditoria-sin-qt.json)) inspeccionó las **`3.933` entradas** del nuevo `.tar.gz` y de sus cuatro archivos comprimidos internos (`castlearq-0.10.0-py3-none-any.whl`, `desktop-dependencies.tar.gz`, `desktop-source.tar.gz` y `openvino-python.tar.gz`), confirmando **`0` coincidencias** de `PySide6`, `shiboken6`, `libQt*`, `libpyside*`, `libshiboken*`, `libqxcb.so`, `.qml` o `.qm`, y **`0` binarios ELF/`.so`** fuera de `openvino-python.tar.gz`.
2. **Adquisición segura desde PyPI en tiempo de instalación (`packaging/install.py` + `packaging/rebuild-audited.sh`):**
   - El instalador consulta exclusivamente por HTTPS los metadatos JSON oficiales de `https://pypi.org` (con lista blanca estricta de redirecciones limitada a `pypi.org` y `files.pythonhosted.org`), comprueba disponibilidad y ausencia de estado *yanked*, descarga de forma atómica (`.part` + `fsync` + `os.replace`) en `${XDG_CACHE_HOME:-$HOME/.cache}/castlearq-desktop/qt-wheels/` y valida tamaño exacto, SHA-256 y metadatos internos `.dist-info/{METADATA,WHEEL}` (`Version: 6.12.0`, `Tag: cp310-abi3-manylinux_2_34_x86_64`) antes de invocar `pip install --no-index --no-deps`.
   - También admite `--qt-wheels-dir` cuando el usuario ya descargó previamente los dos wheels oficiales exactos, rechazando versiones más recientes, etiquetas de plataforma incompatibles, enlaces simbólicos o alteraciones de un solo bit.
   - `packaging/seal_core.py` y `packaging/launch.sh` permanecen **idénticos byte a byte** al baseline acreditado: el sellado criptográfico cubre exclusivamente `app/core-env` (`castlearq 0.10.0` + OpenVINO opcional), dejando `app/desktop-env` no sellado para preservar la sustituibilidad dinámica de bibliotecas LGPL-3.0 por parte del usuario.
3. **Candidato integrado (`0.1.1`):**
   - `inputs/desktop-source.tar.gz` se construyó de forma determinista a partir de `candidato-0.1.1-chat-gguf-publico/suite`, integrando la corrección de refresco de **Biblioteca** (`_pending_artifacts_refresh`) y el módulo y panel público **Chat GGUF general (Vulkan)** (`gguf_profile.py` + `GgufProfilePanel`), cuya campaña de 1.321 pruebas aprobadas (10 omitidas) e inferencia física sobre `Vulkan0` ya fueron acreditadas en las etapas previas.

---

## 2. Tamaño del paquete, comparación e identidad criptográfica

| Métrica / Artefacto | Paquete anterior (con Qt incluido) | Nuevo paquete integrado (Qt desde PyPI) | Diferencia |
| --- | --- | --- | --- |
| `castlearq-desktop-0.1.1-linux-x86_64.tar.gz` | `179.471.428` B (`171,16 MiB` ≈ `171,2 MiB`) | **`86.627.262` B (`82,61 MiB`)** | **`-92.844.166` B (`-88,54 MiB` / `-51,73 %`)** |
| `inputs/desktop-dependencies.tar.gz` | `97.745.749` B (`93,22 MiB`) | **`3.703.526` B (`3,53 MiB`)** | `-94.042.223` B (`-89,69 MiB` / `-96,21 %`) |
| `inputs/openvino-python.tar.gz` (opcional `--openvino`) | `82.833.127` B (`79,00 MiB`) | `82.833.127` B (`79,00 MiB`) | `0` B (sin cambios) |
| `inputs/castlearq-0.10.0-py3-none-any.whl` | `529.585` B (`0,51 MiB`) | `529.585` B (`0,51 MiB`) | `0` B (Core `0.10.0` oficial intacto) |
| `inputs/desktop-source.tar.gz` | `217.501` B (`0,21 MiB`) | `228.224` B (`0,22 MiB`) | `+10.723` B (integra Biblioteca + GGUF público) |

### Hashes SHA-256 verificados

- **Candidato `.tar.gz` reproducible** (dos empaquetados independientes idénticos byte a byte, [empaquetado.log](evidence/empaquetado.log)):
  `e7e8f58eef3ea4a6b23eb4402f7ee4a707393a55e7426ebbfdfbd3fd6548b4c5`
- **Insumos internos del paquete** ([castlearq-desktop-0.1.1-linux-x86_64/SHA256SUMS](castlearq-desktop-0.1.1-linux-x86_64/SHA256SUMS)):
  - `inputs/castlearq-0.10.0-py3-none-any.whl`: `15e1098052f267a22981df2b3609958691cc04cdb0169574e717364327f622d7`
  - `inputs/desktop-source.tar.gz`: `de6fc4fe4c80bdc0e88d7e636e911ea56171d4b3a1e03233a1a4405cdbe7af18`
  - `inputs/desktop-dependencies.tar.gz`: `7064f5531ce321d7f9667b38869f42b4ba522f38c6c6a0139dd2b295ab429804`
  - `inputs/openvino-python.tar.gz`: `4476d8a4d0aac61a502483fd1a3ce630af9b9c6560d71dca2f8fd376e8c1ea94`
  - `inputs/castlearq-icon-dark.svg`: `de67d636f839b191e3007c3ad696c251f9a9a9b7bb80ae1ef9b31b7d0338c231`
  - `packaging/seal_core.py`: `eb7b5a25ddc16b9a332c3bda2a15fa605e7007bb887da8baf9bf1b406dd7b241` (sin cambios)
  - `packaging/launch.sh`: `91cc284e4b2ba86f0d6f9ecfef42cb444a63f76df25935f923adbd9257c8387b` (sin cambios)
- **Dependencias Qt obtenidas externamente desde PyPI en instalación:**
  - `shiboken6-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl` (`279.268` B): `3bde565bb0890044b5c7f63808adddede5abc241e9395a2bfed61919884d6240`
  - `pyside6_essentials-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl` (`84.346.433` B): `16f4b5e41daf49235ae048458243da9efe5f3d8040f9cc5aa454ce69893d3bd9`
- **Runtime externo opcional (aportado por el usuario con `--llama-archive`, no redistribuido):**
  - `llama-b10666-bin-ubuntu-vulkan-x64.tar.gz`: `50fe0c5ffe5d28a8b7c27b083e6f159592eb6d9554c234c434dac43f7bb42588`

---

## 3. Resultados de validación

Los resultados consolidados figuran en [RESULTADOS.tsv](RESULTADOS.tsv):

1. **Instalación limpia desde PyPI en perfil aislado** ([instalacion-limpia-pypi.log](evidence/instalacion-limpia-pypi.log)):
   - Ejecutada desde el `.tar.gz` extraído sobre un `HOME` aislado con espacios en la ruta (`perfil limpio`), sin variables `CASTLEARQ_*` ni acceso al `HOME` real.
   - Descargó y verificó en vivo desde PyPI `shiboken6 6.12.0` y `PySide6-Essentials 6.12.0`, selló `core-env` (`0.10.0`), instaló `desktop-env` (`0.1.1`), comprobó el cierre dinámico de `libqxcb.so` con `ldd` y preparó el `ModelStore` escribible en `6,31 s`.
2. **Ciclo gráfico X11 (`QT_QPA_PLATFORM=xcb`)** ([gui-menu.json](evidence/gui-menu.json), [gui-x11-reporte.json](evidence/gui-x11-reporte.json)):
   - Apertura real del acceso `.desktop` mediante `gio launch` en sesión D-Bus aislada, validación `desktop-file-validate`, renderizado de icono SVG y arranque automático de Core `0.10.0` (`/health` → `{"status": "ok", "version": "0.10.0"}`).
   - Independencia verificada en `/proc/<pid>/{cmdline,environ,maps}` tanto de Desktop como de Core (`0` referencias a `.codex/visualizations` o al `HOME` permanente). Bloqueo concurrente verificado (segunda instancia y `--desinstalar` con Desktop activo devuelven código `75`).
   - **Inicio**, **Biblioteca inicialmente vacía** (`0` artefactos en `ModelStore` escribible), **Model Hub**, **Panel público `Chat GGUF general (Vulkan)`** en *Hardware y runtimes* (estado `Sin configurar`, sonda pública operativa), **importación local GGUF sintética** con refresco inmediato de Biblioteca (`1` artefacto) e **Historial SQLite** persistente verificado en *Chat* (`0` peticiones `POST` de inferencia, `0` cargas reales, cierre limpio `stopped`, puertos `8000` y `8080` libres).
   - Capturas X11 verificadas: [01-inicio-x11.png](evidence/01-inicio-x11.png), [02-biblioteca-vacia-x11.png](evidence/02-biblioteca-vacia-x11.png), [03-model-hub-x11.png](evidence/03-model-hub-x11.png), [04-panel-gguf-publico-x11.png](evidence/04-panel-gguf-publico-x11.png), [05-biblioteca-importacion-sintetica-x11.png](evidence/05-biblioteca-importacion-sintetica-x11.png) y [06-chat-historial-x11.png](evidence/06-chat-historial-x11.png).
3. **Pruebas focalizadas de seguridad, red, interrupción y desinstalación** ([pruebas-instalador.json](evidence/pruebas-instalador.json)):
   - **11 escenarios de integración + 7 guardas unitarias aprobadas**: rechazo de bitflip SHA-256 en ambos wheels Qt, rechazo de versión nueva no autorizada (`6.12.1`) y plataforma incompatible (`aarch64`), rechazo de redirecciones HTTP o dominios ajenos a PyPI, rechazo de artefactos *yanked* y enlaces simbólicos, fallo controlado sin red (`bwrap --unshare-net`) con descarte automático de caché corrupta y recuperación limpia posterior, recuperación tras `SIGKILL` a mitad de construcción con `--openvino` (`2026.4.1`), detección de alteración en el sello de `core-env` manteniendo `desktop-env` sustituible bajo LGPL-3.0, rechazo de archivo `llama.cpp` con hash no oficial, protección frente a colisiones con archivos ajenos y desinstalación/reinstalación conservando byte a byte `ModelStore`, `conversations.sqlite3`, `config.toml` y `gguf-vulkan-profile.json`.
4. **Preservación del entorno permanente e histórico** ([verificacion-permanente.log](evidence/permanente-despues/verificacion-permanente.log)):
   - Los 10 archivos auditados de la instalación permanente y los 21 archivos de los 4 modelos del `ModelStore` permanente (`$HOME/.local/share/castlearq-desktop/models`) permanecen idénticos byte a byte e inodo a inodo. Los manifiestos `SHA256SUMS` de las etapas históricas anteriores se mantienen íntegros.

---

## 4. Licencias, incidencias registradas y siguientes pasos

- El detalle completo de componentes y cautelas de distribución se documenta en [LICENCIAS-Y-REDISTRIBUCION.md](LICENCIAS-Y-REDISTRIBUCION.md), [INVENTARIO-DEPENDENCIAS.tsv](INVENTARIO-DEPENDENCIAS.tsv) y [castlearq-desktop-0.1.1-linux-x86_64/licencias/AVISOS.md](castlearq-desktop-0.1.1-linux-x86_64/licencias/AVISOS.md). No se declara cumplimiento jurídico definitivo únicamente por haber retirado los wheels Qt del paquete ni se adquieren licencias comerciales; continúan vigentes la preservación de carga dinámica sustituible en `desktop-env`, los avisos de atribución LGPL-3.0 / Apache-2.0 / terceros de OpenVINO-NumPy, el uso nominativo de marcas y la prohibición de reintroducir binarios Qt en futuros formatos offline sin cumplir íntegramente la sección 4 de LGPLv3.
- **Incidencias preservadas sin cambio:** `P4A-01` permanece registrada como **NOT REPRODUCED**; `P4A-02` (`SIGSEGV` aislado en `test_catalog_controller`) permanece como **incidencia provisional de causa no confirmada**.
- **Procedimiento de reproducción y recuperación:** documentado en [REPRODUCCION.md](REPRODUCCION.md).
- **Punto de parada respetado:** candidato detenido antes de consolidar el repositorio Git de Desktop, incrementar la versión a `0.2.0` o publicar artefactos.
