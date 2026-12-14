# Insumos binarios externos (NO versionados)

Este directorio aloja los cinco insumos binarios que el procedimiento de
empaquetado reproducible exige bajo `inputs/` del paquete de distribución:

- `castlearq-0.10.0-py3-none-any.whl`
- `castlearq-icon-dark.svg`
- `desktop-dependencies.tar.gz`
- `desktop-source.tar.gz`
- `openvino-python.tar.gz`

Obtén cada archivo y verifica su SHA-256 según `docs/INSUMOS-EXTERNOS.md`.
Ninguno de estos binarios se versiona en Git: los pesos, runtimes y paquetes
de distribución generados quedan excluidos por `.gitignore`.

`castlearq-icon-dark.svg` es idéntico byte a byte a
`src/castlearq_desktop/assets/castlearq-icon-dark.svg` del repositorio
(SHA-256 `de67d636f839b191e3007c3ad696c251f9a9a9b7bb80ae1ef9b31b7d0338c231`),
por lo que puede restaurarse copiando ese asset.
