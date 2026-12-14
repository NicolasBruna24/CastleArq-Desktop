# Changelog — CastleArq Desktop

Los cambios notables de cada versión se documentan en este archivo. El
versionado del producto queda fijado en `0.1.1` para el candidato
acreditado y evoluciona a `0.2.0` en la etapa de preparación de
distribución (construcción, empaquetado, versionado y CI; sin cambios
funcionales).

## [0.2.0] — preparación de distribución pública (2026-12-14)

### Cambiado

- Versión del producto `0.1.1` → `0.2.0` en `pyproject.toml`, instalador
  (`packaging/install.py`: User-Agent y verificación de versión
  instalada), etiqueta de la página de sistema, guiones de empaquetado y
  validación, y textos de distribución (`paquete/`, `licencias/AVISOS.md`,
  `docs/`).
- `packaging/rebuild-audited.sh` adaptado a la estructura definitiva del
  repositorio: resuelve `seal_core.py` desde `packaging/` (repositorio) o
  `tools/` (aplicación instalada), acepta un directorio de trabajo externo
  para mantener el árbol del repositorio limpio y corrige la ruta del
  directorio de artefactos. Conserva verificación de integridad,
  instalación de Core oficial, sellado de Core, separación de entornos,
  obtención verificada de Qt desde PyPI, OpenVINO opcional, ModelStore
  unificado y recuperación ante interrupciones. Funcionamiento comprobado
  en modo `base` y `openvino` (exit 0).
- Documentación de construcción e insumos actualizada: recetas
  deterministas versionadas en `construction/`, hashes nuevos frente a los
  hashes históricos, y bloqueo de recuperación independiente resuelto.

### Añadido

- `construction/`: recetas reproducibles y sin dependencia de rutas
  privadas — `construir-fuentes.sh` (genera `desktop-source.tar.gz` desde
  el árbol del repositorio; reproduce el hash histórico `de6fc4fe…` para
  el árbol `0.1.1`), `construir-dependencias.sh` (reempaqueta o construye
  desde wheels oficiales; reproduce el hash histórico `7064f553…` en modo
  `--normalize`), `construir-openvino.sh` (idem para el conjunto OpenVINO
  opcional; el histórico `4476d8a4…` no era determinista y el
  normalizado es equivalente en contenido con hash nuevo `3796196a…`),
  `construir-paquete.sh` (ensambla el directorio de distribución y su
  `.tar.gz` determinista) y `requirements-insumos.txt` (versiones fijadas
  de los wheels oficiales para reconstrucción con red).
- `.github/workflows/ci.yml`: validación de estructura, pruebas de
  Desktop y del instalador, construcción del paquete Linux `x86_64`,
  auditoría de ausencia de binarios Qt, generación de `SHA256SUMS` y
  conservación de artefactos. Sólo configuración preparada localmente;
  sin automatizaciones de publicación.

### Sin cambios (congelado)

- CastleArq Core `0.10.0` oficial: `0` cambios (wheel PyPI, SHA-256
  `15e1098052f267a22981df2b3609958691cc04cdb0169574e717364327f622d7`).
- Cambios funcionales de Desktop: `0`; ninguna prueba existente fue
  modificada salvo la etiqueta de versión observada por la prueba de la
  página de sistema (`0.1.1` → `0.2.0`), que refleja la versión del
  producto.

### Incidencias conservadas

- `P4A-01`: NOT REPRODUCED.
- `P4A-02`: causa no confirmada (`SIGSEGV` aislado en
  `test_catalog_controller`).
- Validación en segundo equipo: pendiente.

## [0.1.1] — candidato integrado acreditado (2026-12-14)

### Añadido

- Obtención verificada de Qt en tiempo de instalación: `install.sh` +
  `packaging/install.py` descargan exclusivamente `PySide6-Essentials
  6.12.0` y `shiboken6 6.12.0` desde PyPI (HTTPS, lista blanca de
  redirecciones, verificación de tamaño, etiqueta ABI y SHA-256 antes de
  instalar; soporte de `--qt-wheels-dir` sin red).
- Corrección de actualización de **Biblioteca** (`_pending_artifacts_refresh`),
  con pruebas de regresión (`tests/test_biblioteca_refresco_pendiente.py`).
- Configuración pública **GGUF/Vulkan** para el chat general: módulo
  `core/gguf_profile.py` y panel `GgufProfilePanel` en *Hardware y
  runtimes*, con perfil persistente en
  `${XDG_CONFIG_HOME}/castlearq-desktop/gguf-vulkan-profile.json` y
  verificación fail-closed contra el disco.
- **Model Hub**, **OpenVINO** opcional (`--openvino`, conjunto `2026.4.1`)
  y **ModelStore** unificado bajo XDG, conservados de las etapas previas.
- Historial persistente (SQLite) y vista de conversaciones recientes en
  Chat, conservados de las etapas previas.
- Instalación transaccional con recuperación ante interrupción y
  desinstalación (`./install.sh --uninstall`) que conserva los datos del
  usuario.

### Cambiado

- El paquete de distribución deja de redistribuir `2.709` entradas de
  Qt/PySide6/Shiboken6: el `.tar.gz` pasa de `179.471.428` B a
  `86.627.262` B (`-51,73 %`), con `3.933` entradas auditadas y `0`
  coincidencias de binarios Qt fuera de OpenVINO.
- `desktop-env` queda **no sellado** para preservar la sustituibilidad
  dinámica de bibliotecas LGPL-3.0; el sellado `seal_core.py` cubre sólo
  `core-env` (invariable byte a byte desde el baseline).

### Sin cambios (congelado)

- CastleArq Core `0.10.0` oficial (wheel PyPI, SHA-256
  `15e1098052f267a22981df2b3609958691cc04cdb0169574e717364327f622d7`,
  commit `24741f82ee724f0f0ba82187e9d968293caa5c67`): `0` cambios.
- Versión del producto: `0.1.1` (sin incrementar).

### Incidencias conservadas

- `P4A-01`: NOT REPRODUCED.
- `P4A-02`: causa no confirmada (`SIGSEGV` aislado en
  `test_catalog_controller`).
- Validación en segundo equipo: pendiente.

## Consolidación del repositorio definitivo (sin versión de producto)

- Repositorio Git local de Desktop consolidado a partir del candidato
  integrado `castlearq-desktop-0.1.1-linux-x86_64.tar.gz` (SHA-256
  `e7e8f58eef3ea4a6b23eb4402f7ee4a707393a55e7426ebbfdfbd3fd6548b4c5`) y
  de su fuente integrada `inputs/desktop-source.tar.gz` (SHA-256
  `de6fc4fe4c80bdc0e88d7e636e911ea56171d4b3a1e03233a1a4405cdbe7af18`).
- Se conservan código, pruebas, instalador, herramientas de empaquetado y
  sellado, recursos gráficos, licencias, avisos de terceros y
  documentación, sin refactorizaciones ni cambios de comportamiento.
- Única adaptación de herramienta: `validation/probar_instalador.py` lee
  la ruta opcional del archivo histórico de `llama.cpp` desde
  `CASTLEARQ_LLAMA_HIST_ARCHIVE` en lugar de una ruta privada fija
  (comportamiento por defecto idéntico: tarball falso + rechazo por hash).
- Insumos binarios externos documentados con sus hashes en
  `docs/INSUMOS-EXTERNOS.md`; modelos, pesos, entornos virtuales,
  evidencias y paquetes generados excluidos de Git.
