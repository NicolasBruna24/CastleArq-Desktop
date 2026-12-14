# Recetas de construcción determinista — CastleArq Desktop 0.2.0

Este directorio contiene las recetas reproducibles que regeneran los
insumos binarios del paquete de distribución y ensamblan el paquete
final. Ninguna receta depende de rutas privadas ni del directorio
`.codex/visualizations`; todas normalizan orden, propietario, fechas y
permisos (`--sort=name --owner=0 --group=0 --numeric-owner --mtime=@0
--format=gnu --mode='u+rwX,go+rX,go-w'` + `gzip -n`).

| Receta | Propósito |
| --- | --- |
| `construir-fuentes.sh SALIDA.tar.gz` | Genera `desktop-source.tar.gz` desde `README.md`, `pyproject.toml` y `src/` del repositorio. Con el árbol `0.1.1` reproduce el hash histórico `de6fc4fe…` byte a byte. |
| `construir-dependencias.sh SALIDA.tar.gz --normalize CERTIFICADO.tar.gz` | Reempaqueta determinísticamente un bundle acreditado; reproduce `7064f553…` byte a byte. |
| `construir-dependencias.sh SALIDA.tar.gz --from-wheels DIR` | Construye el contenido desde wheels oficiales exactos de PyPI (red; versiones en `requirements-insumos.txt`). Equivalente en contenido; hash nuevo. |
| `construir-openvino.sh SALIDA.tar.gz --normalize CERTIFICADO.tar.gz` | Normaliza el bundle OpenVINO acreditado; el histórico `4476d8a4…` no era determinista. Resultado equivalente en contenido (verificado con `diff -r`), hash nuevo `3796196a…`. |
| `construir-openvino.sh SALIDA.tar.gz --from-wheels DIR` | Construye el contenido OpenVINO desde wheels oficiales exactos de PyPI (red). |
| `construir-paquete.sh DIRECTORIO_SALIDA --insumos DIR` | Verifica los insumos (Core `15e10980…`, deps `7064f553…`, OpenVINO `3796196a…`, ícono `de67d636…`), ensambla `castlearq-desktop-0.2.0-linux-x86_64/`, genera su `SHA256SUMS` y produce el `.tar.gz` determinista (vía `validation/reempacar.sh`). |
| `requirements-insumos.txt` | Versiones y SHA-256 oficiales de los auxiliares de Desktop. Los otros grupos tienen listas separadas para OpenVINO, Core y Qt. |

## Reconstrucción con red (opcional)

```bash
mkdir -p out wheels-deps wheels-openvino
python3.14 -m pip --isolated download --index-url https://pypi.org/simple \
  --require-hashes --only-binary=:all: --no-deps \
  -d wheels-deps -r construction/requirements-insumos.txt
python3.14 -m pip --isolated download --index-url https://pypi.org/simple \
  --require-hashes --only-binary=:all: --no-deps \
  -d wheels-openvino -r construction/requirements-openvino.txt
construction/construir-dependencias.sh out/desktop-dependencies.tar.gz --from-wheels wheels-deps
construction/construir-openvino.sh out/openvino-python.tar.gz --from-wheels wheels-openvino
```

Los hashes se cotejan previamente con PyPI y se versionan en las listas de
requisitos. Cada conjunto se descarga en un directorio nuevo. Los bundles
reconstruidos desde wheels pueden tener hashes distintos a los acreditados.

## Artefactos inmutables (no se reconstruyen)

- Core oficial `castlearq-0.10.0-py3-none-any.whl` (SHA-256 `15e10980…`):
  PyPI / tag `v0.10.0`, commit `24741f82ee724f0f0ba82187e9d968293caa5c67`.
- Wheels Qt de tiempo de instalación (`PySide6-Essentials 6.12.0`,
  `shiboken6 6.12.0`): PyPI, verificados por `install.sh`; nunca se
  redistribuyen.

Detalle completo de hashes y hashes históricos en
`docs/INSUMOS-EXTERNOS.md` y `docs/CONSTRUCCION.md`.
