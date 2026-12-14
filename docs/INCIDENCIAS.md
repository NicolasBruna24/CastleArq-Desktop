# Incidencias conocidas, compatibilidad y limitaciones — Desktop 0.2.0

Registro conservado sin cambios desde la campaña acreditada
(`CastleArq-Desktop-0.1.1-Redistribucion-Qt-PyPI`, veredicto PASS).

## 1. Incidencias preservadas

- **`P4A-01`: NOT REPRODUCED.** Riesgo residual documentado en el ciclo de
  vida de wrappers Qt; no se logró reproducir en ninguna campaña. No bloquea
  la distribución inicial acotada a Linux/X11.
- **`P4A-02`: causa no confirmada.** `SIGSEGV` aislado observado en
  `test_catalog_controller` durante pruebas previas; permanece como
  incidencia provisional de causa no confirmada.

## 2. Compatibilidad acreditada

- Linux `x86_64`, Ubuntu `26.10`, `glibc` compatible con
  `manylinux_2_34_x86_64`, CPython `3.14` (acreditado `3.14.8`).
- Sesión gráfica **X11** (`QT_QPA_PLATFORM=xcb`; alojada sobre XWayland en
  el equipo de validación).
- CastleArq Core `0.10.0` oficial (PyPI, commit
  `24741f82ee724f0f0ba82187e9d968293caa5c67`).
- Qt `6.12.0` (`PySide6-Essentials` + `shiboken6`) obtenido de PyPI en
  instalación; no redistribuido.
- **Runtime `llama.cpp b10666` (Vulkan) como dependencia externa**: no se
  redistribuye; lo proporciona el usuario desde la release oficial
  `ggml-org/llama.cpp` y se verifica por SHA-256 estricto.

Fuera del alcance acreditado (sin soporte declarado): Wayland nativo,
otras distribuciones, otras arquitecturas, otros ABI de Python y soporte
general para GPU no verificada.

## 3. Validaciones pendientes

- **Validación en segundo equipo independiente: PENDIENTE.**

El bloqueo de recuperación independiente de los insumos binarios de
construcción documentado en `docs/INSUMOS-EXTERNOS.md` §3 quedó
**resuelto en Desktop `0.2.0`**: las recetas deterministas de
`construction/` regeneran `desktop-source.tar.gz` y
`desktop-dependencies.tar.gz` con los hashes históricos exactos y
producen un `openvino-python.tar.gz` normalizado equivalente en
contenido (hash nuevo documentado). El hash histórico de OpenVINO
(`4476d8a4…`) no era determinista y no se reproduce byte a byte.

## 4. Aclaración de las comprobaciones intermedias de preservación

Durante la etapa de redistribución Qt se ejecutaron comprobaciones
intermedias de preservación de la instalación permanente que
finalizaron con código de salida `1`. Según los registros disponibles
(`evidence/permanente-despues/verificacion-permanente.log` y
`docs/RESULTADOS.tsv`), tales comprobaciones se evaluaron contra
estados todavía no creados en ese punto del procedimiento (por ejemplo,
el `ModelStore` "no creado (pendiente)" registrado en el
`preservacion.log` previo), no contra fallos de preservación. La
verificación definitiva posterior registró todos los controles en OK
(`PERMANENT_INSTALLATION_AND_MODELS_IDENTICAL_NANOSECOND=true`) y
veredicto PASS. No se elimina ni reescribe ningún resultado original;
esta entrada sólo aclara la interpretación de los códigos intermedios.

No se repiten inferencias físicas ni campañas completas sin cambios
funcionales que así lo justifiquen, y no se insiste en pruebas para
forzar un PASS.

## 5. Licencias y redistribución

Detalle completo en `docs/LICENCIAS-Y-REDISTRIBUCION.md`,
`docs/INVENTARIO-DEPENDENCIAS.tsv` y `licencias/AVISOS.md`. Qt/PySide6/
Shiboken6 (LGPL-3.0) no se redistribuyen: se descargan de PyPI en
instalación y permanecen sustituibles dinámicamente en `desktop-env`
(entorno no sellado). Prohibido reintroducir binarios Qt en futuros
formatos offline sin cumplir íntegramente la sección 4 de LGPLv3.
