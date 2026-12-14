# Construcción y empaquetado reproducible — CastleArq Desktop 0.2.0

Este documento describe cómo construir, probar y empaquetar CastleArq
Desktop `0.2.0` a partir exclusivamente de este repositorio más los
insumos externos fijados en `docs/INSUMOS-EXTERNOS.md`. Ningún paso
requiere acceso a rutas privadas de campañas previas ni al directorio
`.codex/visualizations`.

## 1. Requisitos de construcción

- Linux `x86_64`, CPython `3.14` (acreditado `3.14.8`) con `venv`.
- `bash`, GNU `tar`, `gzip`, `sha256sum`, `util-linux` (`flock`), `ldd`.
- Para el empaquetado: los insumos binarios de `construction/` (Core
  oficial, dependencias y OpenVINO opcional) verificados según
  `docs/INSUMOS-EXTERNOS.md`. `desktop-source.tar.gz` se genera desde el
  propio árbol del repositorio.
- Para CI: PyPI accesible para obtener los wheels fijados por versión y
  SHA-256 en `construction/requirements-*.txt`. CI usa Ubuntu 24.04 y
  CPython 3.14.8 para pruebas automatizadas. La validación de la plataforma
  de usuario se mantiene acotada a Ubuntu 26.10 y X11.

## 2. Desarrollo y pruebas

```bash
python3.14 -m venv .venv
.venv/bin/python -m pip install -e ".[test]"
.venv/bin/python -m pytest
```

`pyproject.toml` configura `pythonpath = ["src"]` y `testpaths = ["tests"]`,
por lo que las pruebas se ejecutan desde la raíz del repositorio sin
instalación previa. El conjunto acreditado de la campaña de integración fue
de `1.321` pruebas aprobadas (`10` omitidas) sobre Qt `6.12.0` obtenido de
PyPI. En `0.2.0` sólo se actualizó la etiqueta de versión observada por la
prueba de la página de sistema (`0.1.1` → `0.2.0`); no hubo cambios
funcionales.

## 3. Recetas deterministas de insumos (`construction/`)

El bloqueo de recuperación independiente documentado en la etapa `0.1.1`
(`docs/INSUMOS-EXTERNOS.md` §3 histórico) quedó resuelto con recetas
versionadas y sin dependencia de rutas privadas:

| Receta | Salida | Resultado verificado |
| --- | --- | --- |
| `construction/construir-fuentes.sh SALIDA.tar.gz` | `desktop-source.tar.gz` desde `README.md`, `pyproject.toml` y `src/` del repositorio | Con el árbol `0.1.1` reproduce el hash histórico `de6fc4fe…` **byte a byte** |
| `construction/construir-dependencias.sh SALIDA.tar.gz --normalize CERTIFICADO.tar.gz` | reempaqueta determinísticamente un bundle acreditado | Reproduce el hash histórico `7064f553…` **byte a byte** |
| `construction/construir-dependencias.sh SALIDA.tar.gz --from-wheels DIR` | construye el contenido desde wheels oficiales exactos de PyPI (red; versiones en `requirements-insumos.txt`) | Equivalente en contenido; hash nuevo |
| `construction/construir-openvino.sh SALIDA.tar.gz --normalize CERTIFICADO.tar.gz` | reempaqueta determinísticamente el bundle OpenVINO acreditado | El histórico `4476d8a4…` **no era determinista**; el normalizado es equivalente en contenido (verificado con `diff -r`) con hash nuevo `3796196af44f2906e27a7ee513e58b4e84b8fa06290ac8f95fbc11ff810b6fde` (`82.779.403` B) |
| `construction/construir-openvino.sh SALIDA.tar.gz --from-wheels DIR` | construye el contenido desde wheels oficiales exactos de PyPI (red) | Equivalente en contenido; hash nuevo |

Todas las recetas normalizan orden (`--sort=name`), propietario
(`--owner=0 --group=0 --numeric-owner`), fechas (`--mtime=@0`) y permisos
(`--mode='u+rwX,go+rX,go-w'`), y comprimen con `gzip -n`; el mismo árbol
produce siempre el mismo archivo.

El Core oficial (`castlearq-0.10.0-py3-none-any.whl`, SHA-256 `15e10980…`)
y los wheels Qt de tiempo de instalación no se reconstruyen: son artefactos
inmutables de fuentes oficiales verificadas (PyPI / tag `v0.10.0`).

## 4. Reconstrucción del paquete de distribución

`construction/construir-paquete.sh` ensambla el directorio de distribución
y su `.tar.gz` determinista:

```bash
RUTA_REPO=/ruta/al/CastleArq-Desktop
INSUMOS=/ruta/insumos   # wheel Core, desktop-dependencies.tar.gz, openvino-python.tar.gz
bash "$RUTA_REPO/construction/construir-paquete.sh" /tmp/salida --insumos "$INSUMOS"
sha256sum /tmp/salida/castlearq-desktop-0.2.0-linux-x86_64.tar.gz
```

Correspondencia repo → paquete:

| En este repositorio | En el paquete de distribución |
| --- | --- |
| `paquete/README.md` | `README.md` |
| `paquete/REQUISITOS.md` | `REQUISITOS.md` |
| receta `construir-fuentes.sh` (o insumo ya construido) | `inputs/desktop-source.tar.gz` |
| insumos verificados | `inputs/` (Core, deps, OpenVINO, ícono) |
| `install.sh` | `install.sh` |
| `packaging/` | `packaging/` |
| `licencias/` | `licencias/` |

El guion verifica los hashes de los insumos, genera `SHA256SUMS` interno
(orden `LC_ALL=C`) y empaqueta con los mismos flags deterministas de
`validation/reempacar.sh`. El ícono se toma de
`src/castlearq_desktop/assets/castlearq-icon-dark.svg` (idéntico al
acreditado `de67d636…`).

### Equivalencia frente a reproducción byte a byte

- El árbol fuente `0.1.1` del repositorio reproduce `de6fc4fe…` y el
  bundle de dependencias reproduce `7064f553…` **byte a byte**; por tanto
  el candidato `0.1.1` acreditado (`e7e8f58e…`, `86.627.262` B) es
  reproducible desde este repositorio restaurando los tres insumos
  binarios restantes.
- El paquete `0.2.0` tiene hashes **nuevos y esperados**: cambia la
  versión del producto (fuente, textos, manifiestos) y el bundle OpenVINO
  se normaliza. No se exige que un paquete `0.2.0` coincida con el
  histórico `0.1.1`; su identidad se establece por su propio
  `SHA256SUMS` y por la verificación de insumos de cada receta.

## 5. Reconstrucción de entornos (`packaging/rebuild-audited.sh`)

Adaptado a la estructura definitiva del repositorio:

```bash
bash packaging/rebuild-audited.sh INSUMOS [base|openvino] WHEELS_QT [WORKDIR]
```

- `INSUMOS`: directorio con `castlearq-0.10.0-py3-none-any.whl`,
  `desktop-dependencies.tar.gz` y (en modo `openvino`)
  `openvino-python.tar.gz` verificados.
- `WHEELS_QT`: directorio con los wheels oficiales exactos de
  `PySide6-Essentials 6.12.0` y `shiboken6 6.12.0`.
- `WORKDIR` (opcional): si se indica, la construcción se realiza allí sin
  modificar el árbol del repositorio (copia fuentes + `seal_core.py`); si
  se omite, se usa el contrato del instalador (extracción vacía del
  paquete).

Conserva: verificación de integridad, instalación de Core oficial,
sellado de Core (`seal_core.py`), separación de `core-env`/`desktop-env`,
obtención verificada de Qt desde PyPI, OpenVINO opcional, ModelStore
unificado y recuperación ante interrupciones. Funcionamiento comprobado en
modo `base` y `openvino` sobre el árbol `0.2.0` (exit 0; wheel
`castlearq_desktop-0.2.0-py3-none-any.whl` generado y verificado por
`verify_candidate`).

## 6. Instalación (usuario final)

```bash
tar -xzf castlearq-desktop-0.2.0-linux-x86_64.tar.gz
cd castlearq-desktop-0.2.0-linux-x86_64
sha256sum --check --strict SHA256SUMS
./install.sh            # sin sudo; descarga Qt 6.12.0 verificada desde PyPI
```

Detalle completo en `paquete/README.md` y `paquete/REQUISITOS.md`.

## 7. Herramientas de validación

- `packaging/seal_core.py`: sellado criptográfico de `core-env`
  (invariable desde el baseline acreditado; cubre sólo Core + OpenVINO).
- `validation/auditar_ausencia_qt.py`: auditoría recursiva de ausencia de
  binarios Qt en el `.tar.gz`.
- `validation/probar_instalador.py`: pruebas focalizadas del instalador
  (requiere `bwrap`; el escenario del archivo histórico de `llama.cpp` usa
  la variable opcional `CASTLEARQ_LLAMA_HIST_ARCHIVE`; sin ella emplea un
  tarball falso y verifica el rechazo por hash).
- `validation/validar_x11_limpio.py`: validación gráfica X11 en perfil
  aislado (requiere `DISPLAY` X11 y `QT_QPA_PLATFORM=xcb`).
- `validation/reempacar.sh`: verificación interna + empaquetado
  determinista de un directorio de distribución.

## 8. Restricciones de esta etapa

- Versión del producto `0.2.0`; `0` cambios funcionales y `0` cambios de
  Core (`0.10.0` oficial invariable).
- Sin commits, sin tags, sin push, sin publicaciones.
- Los binarios de runtimes, modelos, evidencias históricas, entornos
  virtuales y paquetes de distribución generados no se versionan
  (`.gitignore`).
