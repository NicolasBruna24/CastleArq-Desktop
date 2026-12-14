# Insumos externos exactos — CastleArq Desktop 0.2.0

El repositorio conserva únicamente fuentes, pruebas, guiones, licencias y
documentación. Los binarios de construcción y ejecución **no se versionan**.
Esta tabla fija cada insumo externo con su tamaño y SHA-256. Las recetas
deterministas de `construction/` (ver `docs/CONSTRUCCION.md` §3) permiten
regenerar los bundles derivados desde este repositorio y de las fuentes
oficiales verificadas, sin dependencia de `.codex/visualizations`.

## 1. Insumos del paquete de distribución (`inputs/` del paquete)

| Archivo | Tamaño (B) | SHA-256 | Fuente / receta autorizada |
| --- | --- | --- | --- |
| `castlearq-0.10.0-py3-none-any.whl` | `529.585` | `15e1098052f267a22981df2b3609958691cc04cdb0169574e717364327f622d7` | PyPI oficial / `github.com/NicolasBruna24/CastleArq` tag `v0.10.0`, commit `24741f82ee724f0f0ba82187e9d968293caa5c67` (invariable) |
| `castlearq-icon-dark.svg` | `1.348` | `de67d636f839b191e3007c3ad696c251f9a9a9b7bb80ae1ef9b31b7d0338c231` | Derivable del repositorio: idéntico a `src/castlearq_desktop/assets/castlearq-icon-dark.svg` |
| `desktop-source.tar.gz` | `228.457` | `b7ca8f47ff76891e6251b5b27b644f2c3bf5698fe6dab3ac8b96634bd2eacccb` | `construction/construir-fuentes.sh` desde el árbol `0.2.0` del repositorio (determinista) |
| `desktop-dependencies.tar.gz` | `3.703.526` | `7064f5531ce321d7f9667b38869f42b4ba522f38c6c6a0139dd2b295ab429804` | `construction/construir-dependencias.sh` (reproduce el hash histórico byte a byte; alternativa `--from-wheels` con las versiones de `construction/requirements-insumos.txt`) |
| `openvino-python.tar.gz` | `82.779.403` | `3796196af44f2906e27a7ee513e58b4e84b8fa06290ac8f95fbc11ff810b6fde` | `construction/construir-openvino.sh` (normalización determinista del bundle acreditado; el histórico `4476d8a4d0aac61a502483fd1a3ce630af9b9c6560d71dca2f8fd376e8c1ea94`, `82.833.127` B, **no era determinista** y no se reproduce byte a byte; contenido verificado equivalente con `diff -r`) |

Componentes del bundle OpenVINO (fijados): OpenVINO `2026.4.1`, GenAI
`2026.4.1.0`, Tokenizers `2026.4.1.0`, Telemetry `2025.2.0`, NumPy `2.5.5`
y `packaging 26.3` (wheels `cp314` manylinux `x86_64`).

Verificación tras colocar los insumos:

```bash
sha256sum --check --strict <<'EOF'
15e1098052f267a22981df2b3609958691cc04cdb0169574e717364327f622d7  castlearq-0.10.0-py3-none-any.whl
de67d636f839b191e3007c3ad696c251f9a9a9b7bb80ae1ef9b31b7d0338c231  castlearq-icon-dark.svg
b7ca8f47ff76891e6251b5b27b644f2c3bf5698fe6dab3ac8b96634bd2eacccb  desktop-source.tar.gz
7064f5531ce321d7f9667b38869f42b4ba522f38c6c6a0139dd2b295ab429804  desktop-dependencies.tar.gz
3796196af44f2906e27a7ee513e58b4e84b8fa06290ac8f95fbc11ff810b6fde  openvino-python.tar.gz
EOF
```

## 2. Runtimes y wheels obtenidos en tiempo de instalación (no versionados)

| Componente | Versión | SHA-256 | Fuente autorizada |
| --- | --- | --- | --- |
| `shiboken6-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl` | `6.12.0` (`279.268` B) | `3bde565bb0890044b5c7f63808adddede5abc241e9395a2bfed61919884d6240` | PyPI (`files.pythonhosted.org`), descarga verificada por `install.sh` |
| `pyside6_essentials-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl` | `6.12.0` (`84.346.433` B) | `16f4b5e41daf49235ae048458243da9efe5f3d8040f9cc5aa454ce69893d3bd9` | PyPI (`files.pythonhosted.org`), descarga verificada por `install.sh` |
| `llama-b10666-bin-ubuntu-vulkan-x64.tar.gz` (opcional, `--llama-archive`) | `b10666` | `50fe0c5ffe5d28a8b7c27b083e6f159592eb6d9554c234c434dac43f7bb42588` | Release oficial `b10666` de `github.com/ggml-org/llama.cpp`; NO se redistribuye |
| CPython | `3.14` (acreditado `3.14.8`) | No aplica | Sistema operativo; NO se redistribuye |

## 3. Recuperación independiente (resuelta en 0.2.0)

El bloqueo documentado en `0.1.1` (los bundles `desktop-source`,
`desktop-dependencies` y `openvino-python` sólo existían como artefactos
derivados del paquete acreditado) quedó resuelto:

1. **`desktop-source.tar.gz`**: la receta determinista quedó documentada y
   versionada (`construction/construir-fuentes.sh`). Con el árbol `0.1.1`
   del repositorio reproduce el hash histórico `de6fc4fe…` **byte a
   byte**; para `0.2.0` produce el hash nuevo `b7ca8f47…` (cambio de
   versión del producto).
2. **`desktop-dependencies.tar.gz`**: la receta
   `construction/construir-dependencias.sh --normalize` reproduce el hash
   histórico `7064f553…` **byte a byte**; `--from-wheels` lo reconstruye
   desde wheels oficiales exactos de PyPI con versiones y SHA-256 fijados en
   `construction/requirements-insumos.txt`.
3. **`openvino-python.tar.gz`**: el bundle histórico `4476d8a4…` se
   generó sin normalizar (propietario y fechas reales) y **no es
   reproducible byte a byte**. La receta
   `construction/construir-openvino.sh --normalize` produce un
   empaquetado determinista **equivalente en contenido** (verificado con
   `diff -r`) bajo el hash nuevo `3796196a…`; `--from-wheels` lo
   reconstruye desde los wheels oficiales exactos de PyPI.

Los SHA-256 de los wheels de OpenVINO están en
`construction/requirements-openvino.txt`; los de Core y Qt en
`construction/requirements-core.txt` y `construction/requirements-qt.txt`.
CI verifica los hashes fijados antes de instalar o desempaquetar.
Los hashes de las tablas identifican el artefacto acreditado y sus bundles;
un empaquetado de CI desde wheels verificados es un artefacto de validación.
