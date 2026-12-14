"""Run the private Core's local importer with the standalone GGUF restriction."""

import sys
from pathlib import Path

from castlearq.gguf_reader import GGUFReadError, read_split_metadata
from castlearq.main import main


def import_standalone(path: str) -> int:
    try:
        read_split_metadata(Path(path))
    except GGUFReadError as error:
        if str(error) != "GGUF split index or count is missing":
            print("Core no pudo verificar un archivo GGUF individual legible.", file=sys.stderr)
            return 2
    else:
        print("El perfil actual solo admite GGUF de un archivo.", file=sys.stderr)
        return 2
    sys.argv[1:] = ["import", path, "--json"]
    return main()


if __name__ == "__main__":
    raise SystemExit(import_standalone(sys.argv[1]))
