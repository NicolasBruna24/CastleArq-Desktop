#!/usr/bin/python3.14 -IBS
# SPDX-License-Identifier: Apache-2.0
"""DEB trust boundary. No site initialization, user configuration or imports before verification."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1] / "lib/castlearq-desktop/@BUILD@"
PIN = "@PIN@"
PYTHON = Path("/usr/bin/python3.14")


def require(condition, message="Instalación dañada o incompleta. Reinstala CastleArq."):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def system_python():
    # The OS interpreter is in the administrator's trust domain. Check the
    # installed Ubuntu package on every start, not a hash from the build VM.
    require(sys.version_info[:2] == (3, 14) and sys.flags.isolated and sys.flags.no_site)
    require(Path("/proc/self/exe").readlink() == PYTHON)
    for parent in (PYTHON, *PYTHON.parents):
        info = parent.lstat()
        require(info.st_uid == 0 and not info.st_mode & 0o022 and not parent.is_symlink())
    package = "python3.14-minimal"
    env = {"PATH": "/usr/bin", "LC_ALL": "C"}
    status = subprocess.check_output(
        ["/usr/bin/dpkg-query", "-W", "-f=${Status}", package], env=env, text=True)
    require(status == "install ok installed", "Python 3.14 necesita reparación mediante APT.")
    report = subprocess.check_output(
        ["/usr/bin/dpkg", "--verify", package], env=env, text=True)
    require(not any(s.endswith(" " + str(PYTHON)) for s in report.splitlines()),
            "El intérprete difiere del paquete instalado por Ubuntu.")


def inventory(root):
    files = {}
    for p in sorted(root.rglob("*")):
        name = p.relative_to(root).as_posix()
        mode = p.lstat().st_mode
        if stat.S_ISLNK(mode):
            files[name] = "link:" + str(p.readlink())
        elif stat.S_ISDIR(mode):
            require(not mode & 0o022)
        else:
            require(stat.S_ISREG(mode) and not mode & 0o022)
            if name != "core-pin.json":
                files[name] = digest(p)
    return files


def verify():
    system_python()
    require(not ROOT.is_symlink())
    manifest = ROOT / "core-pin.json"
    require(not manifest.is_symlink() and digest(manifest) == PIN)
    data = json.loads(manifest.read_bytes())
    require(data["files"] == inventory(ROOT))
    python = ROOT / "core-env/bin/python"
    require(python.readlink() == PYTHON)
    return dict(data, python=str(python))


def private_dir(path):
    path.mkdir(mode=0o700, exist_ok=True, parents=True)
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
            and not info.st_mode & 0o077, f"Directorio privado inseguro: {path}")
    return path


def prepare():
    require(os.getuid() != 0 and os.getuid() == os.geteuid(), "Inicia como usuario normal.")
    os.umask(0o077)
    home = Path.home()
    os.environ.setdefault("XAUTHORITY", str(home / ".Xauthority"))
    for key in list(os.environ):
        if key.startswith(("CASTLEARQ_", "PYTHON", "LD_", "QT_", "QML", "VK_", "GGML_", "LLAMA_")) or key in (
                "SSLKEYLOGFILE", "OPENSSL_CONF", "OPENSSL_MODULES", "DPKG_ROOT", "DPKG_ADMINDIR"):
            del os.environ[key]
    os.environ["PATH"] = "/usr/bin:/bin"
    os.chdir(ROOT)
    pin = verify()

    def xdg(kind, default):
        base = Path(os.environ.get("XDG_" + kind + "_HOME", ""))
        return private_dir((base if base.is_absolute() else home/default) / "castlearq-desktop-deb")

    data = xdg("DATA", ".local/share")
    config = xdg("CONFIG", ".config")
    state = xdg("STATE", ".local/state")
    cache = xdg("CACHE", ".cache")
    store = private_dir(data / "models")
    settings = private_dir(config / "castlearq") / "config.toml"
    if not settings.exists():
        with settings.open("x") as f:
            f.write("[models]\ndirectory = " + json.dumps(str(store), ensure_ascii=False) + "\n")
    require(not settings.is_symlink() and settings.is_file())
    env = dict(PYTHONDONTWRITEBYTECODE="1", XDG_DATA_HOME=data, XDG_CONFIG_HOME=config, XDG_CACHE_HOME=cache,
               XDG_STATE_HOME=state, TMPDIR=private_dir(state/"tmp"), HOME=private_dir(state/"home"),
               CASTLEARQ_IDENTITY_REGISTRY_ROOT=private_dir(state/"identity"),
               CASTLEARQ_ACQUISITION_BINDINGS_ROOT=private_dir(state/"bindings"),
               CASTLEARQ_ADMITTED_MODELS_ROOT=private_dir(state/"descriptions"),
               CASTLEARQ_LLAMA_RUNTIME=ROOT/"runtime/llama.cpp/llama",
               CASTLEARQ_DESKTOP_PRIVATE_CORE_PYTHON=pin["python"],
               CASTLEARQ_DESKTOP_MODEL_HUB_PIN=ROOT/"core-pin.json",
               CASTLEARQ_DESKTOP_AUTOSTART="1", QT_QPA_PLATFORM="xcb", QT_X11_NO_MITSHM="1")
    os.environ.update({k: str(v) for k, v in env.items()})
    # Lock the data directory across admission, session and shutdown.
    lock = os.open(data, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    sys.path[:0] = [str(ROOT/"desktop"), "/usr/lib/python3/dist-packages"]
    return pin


def main():
    require(len(sys.argv) == 1, "Uso: castlearq-desktop")
    pin = prepare()
    from castlearq_desktop.core import deb_transport
    deb_transport.enable()
    from castlearq_desktop.app import main as start
    return start(deb=(pin, verify))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print("CastleArq:", exc, file=sys.stderr)
        sys.exit(2)
