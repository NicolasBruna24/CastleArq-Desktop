# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Verify the installed files of the private Model Hub candidate."""
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path


CANDIDATE_SEAL = "7ff8474b889906481711eea22ba237bfd0b281cf34b869a3af0e01d411730c3b"


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def verify_candidate(manifest, seal, python):
    raw = Path(manifest).read_bytes()
    if sha256(raw).hexdigest() != seal:
        raise ValueError("El manifiesto del Core privado no coincide con su huella.")
    pin = json.loads(raw)
    if python != pin["python"] or not os.access(python, os.X_OK):
        raise ValueError("El intérprete no pertenece al candidato privado.")
    env = Path(python).parent.parent
    site = env / pin["site_packages"]
    package = site / "castlearq"
    wheel = Path(manifest).parent / pin["wheel"]
    expected = pin["installed"]
    roots = (package, *(site / name for name in pin.get("runtime_roots", ())))
    files = {p.relative_to(site).as_posix(): p for root in roots for p in root.rglob("*") if p.is_file()}
    if (digest(Path(python)) != pin["python_sha256"]
            or digest(env / "pyvenv.cfg") != pin["venv_sha256"]
            or digest(wheel) != pin["wheel_sha256"]
            or any(site.glob("*.pth")) or any(site.glob("sitecustomize*"))
            or expected.keys() != files.keys()
            or any(p.is_symlink() or digest(p) != expected[name] for name, p in files.items())):
        raise ValueError("La instalación del Core privado no coincide con el candidato autorizado.")
    return pin


def owns_native_listener(pid):
    """Check that the owned Linux process serves the fixed IPv4 loopback port."""
    if pid is None:
        return False
    try:
        descriptors = set()
        for fd in (Path("/proc") / str(pid) / "fd").iterdir():
            try:
                descriptors.add(os.readlink(fd))
            except FileNotFoundError:
                continue  # another request closed this descriptor
        for line in Path("/proc/net/tcp").read_text().splitlines()[1:]:
            fields = line.split()
            if fields[1] == "0100007F:1F40" and fields[3] == "0A":
                return f"socket:[{fields[9]}]" in descriptors
    except OSError:
        return False
    return False
