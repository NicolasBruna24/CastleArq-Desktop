"""Record the exact official Core wheel and its installed runtime."""
import hashlib
from importlib.metadata import distributions
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    env = ROOT / "core-env"
    site = env / "lib/python3.14/site-packages"
    python = env / "bin/python"
    (wheel,) = (ROOT / "artifacts").glob("castlearq-*.whl")
    runtimes = {"numpy", "openvino", "openvino-genai", "openvino-tokenizers", "openvino-telemetry", "packaging"}
    (core,) = (dist for dist in distributions(path=[str(site)]) if dist.metadata["Name"] == "castlearq")
    if core.version != "0.10.0":
        raise RuntimeError("El perfil privado requiere CastleArq Core 0.10.0.")
    names = {name.replace("-", "_") for name in runtimes}
    roots = [p for p in site.iterdir() if p.name in names | {"numpy.libs"} or (
        p.name.endswith(".dist-info") and p.name.split("-", 1)[0] in names
    )]
    versions = {dist.metadata["Name"].lower().replace("_", "-"): dist.version
                for dist in distributions(path=[str(site)])
                if dist.metadata["Name"].lower().replace("_", "-") in runtimes}
    if set(versions) != (runtimes if "--openvino" in sys.argv else set()):
        raise RuntimeError("El SDK privado está incompleto.")
    record = {
        "branch": "main",
        "commit": (ROOT / "evidence/core-commit.txt").read_text().strip(),
        "version": core.version,
        "source": "PyPI",
        "base": (ROOT / "evidence/core-base.txt").read_text().strip(),
        "tree": (ROOT / "evidence/core-tree.txt").read_text().strip(),
        "python": str(python),
        "python_sha256": digest(python),
        "venv_sha256": digest(env / "pyvenv.cfg"),
        "site_packages": site.relative_to(env).as_posix(),
        "wheel": wheel.relative_to(ROOT).as_posix(),
        "wheel_sha256": digest(wheel),
        "openvino_runtime": versions,
        "runtime_roots": sorted(p.name for p in roots),
        "installed": {
            p.relative_to(site).as_posix(): digest(p)
            for folder in (site / "castlearq", *sorted(roots))
            for p in sorted(folder.rglob("*")) if p.is_file()
        },
    }
    manifest = ROOT / "core-pin.json"
    manifest.write_text(json.dumps(record, indent=2) + "\n")
    print(digest(manifest))


if __name__ == "__main__":
    main()
