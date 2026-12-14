"""Install CastleArq Desktop, fetching pinned Qt wheels directly from PyPI with strict SHA-256 verification."""
import argparse
import email.parser
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPSHandler, HTTPRedirectHandler, Request, build_opener
from zipfile import BadZipFile, ZipFile

NAME = "castlearq-desktop"
LLAMA_SHA256 = "50fe0c5ffe5d28a8b7c27b083e6f159592eb6d9554c234c434dac43f7bb42588"
ALLOWED_PYPI_HOSTS = frozenset({"pypi.org", "files.pythonhosted.org"})
EXPECTED_WHEEL_TAG = "cp310-abi3-manylinux_2_34_x86_64"
NETWORK_TIMEOUT_SECONDS = 25

# Exact pinned Qt dependencies obtained directly from PyPI at installation time.
# Newer versions, different ABI/platform tags, or altered SHA-256 digests are rejected.
QT_WHEELS = (
    {
        "distribution": "shiboken6",
        "metadata_name": "shiboken6",
        "version": "6.12.0",
        "filename": "shiboken6-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl",
        "size": 279268,
        "sha256": "3bde565bb0890044b5c7f63808adddede5abc241e9395a2bfed61919884d6240",
        "pypi_json": "https://pypi.org/pypi/shiboken6/6.12.0/json",
    },
    {
        "distribution": "PySide6-Essentials",
        "metadata_name": "PySide6_Essentials",
        "version": "6.12.0",
        "filename": "pyside6_essentials-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl",
        "size": 84346433,
        "sha256": "16f4b5e41daf49235ae048458243da9efe5f3d8040f9cc5aa454ce69893d3bd9",
        "pypi_json": "https://pypi.org/pypi/PySide6-Essentials/6.12.0/json",
    },
)


class _StrictPyPIRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlparse(newurl)
        if parsed.scheme != "https" or parsed.hostname not in ALLOWED_PYPI_HOSTS:
            raise ValueError(f"Redirección rechazada hacia un origen no autorizado: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _https_opener():
    context = ssl.create_default_context()
    return build_opener(HTTPSHandler(context=context), _StrictPyPIRedirectHandler())


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def validate_qt_wheel_file(wheel_path, spec):
    """Verify regular file, exact filename, size, SHA-256, and internal WHEEL/METADATA contracts."""
    if not os.path.lexists(wheel_path):
        raise ValueError(f"Falta el wheel requerido de {spec['distribution']} {spec['version']}: {wheel_path.name}")
    if wheel_path.is_symlink() or not wheel_path.is_file():
        raise ValueError(f"El artefacto Qt no es un archivo regular válido: {wheel_path}")
    if wheel_path.name != spec["filename"]:
        raise ValueError(f"Nombre de wheel no autorizado: {wheel_path.name} (esperado {spec['filename']})")
    actual_size = wheel_path.stat().st_size
    if actual_size != spec["size"]:
        raise ValueError(
            f"Tamaño inválido para {wheel_path.name}: {actual_size} B (esperado {spec['size']} B)."
        )
    actual_sha = digest(wheel_path)
    if actual_sha != spec["sha256"]:
        raise ValueError(
            f"SHA-256 inválido para {wheel_path.name}: {actual_sha} "
            f"(esperado {spec['sha256']}). No se aceptan archivos alterados ni versiones distintas."
        )
    dist_info = f"{spec['metadata_name'].lower()}-{spec['version']}.dist-info"
    try:
        with ZipFile(wheel_path, "r") as zf:
            names = set(zf.namelist())
            meta_entry = f"{dist_info}/METADATA"
            wheel_entry = f"{dist_info}/WHEEL"
            if meta_entry not in names or wheel_entry not in names:
                raise ValueError(f"Estructura .dist-info incompatible dentro de {wheel_path.name}.")
            parser = email.parser.BytesParser()
            meta = parser.parsebytes(zf.read(meta_entry))
            wheel_doc = parser.parsebytes(zf.read(wheel_entry))
    except BadZipFile as error:
        raise ValueError(f"Archivo wheel corrupto ({wheel_path.name}): {error}") from error
    if meta.get("Version") != spec["version"]:
        raise ValueError(
            f"Versión interna incompatible en {wheel_path.name}: {meta.get('Version')!r} != {spec['version']!r}"
        )
    tags = set(wheel_doc.get_all("Tag") or ())
    if EXPECTED_WHEEL_TAG not in tags:
        raise ValueError(f"Etiqueta ABI/plataforma incompatible en {wheel_path.name}: {sorted(tags)}")


def resolve_pypi_artifact(opener, spec):
    """Query official PyPI JSON metadata for the exact version and verify the authorized download URL and digest."""
    parsed_meta = urlparse(spec["pypi_json"])
    if parsed_meta.scheme != "https" or parsed_meta.hostname != "pypi.org":
        raise ValueError(f"Origen de metadatos no autorizado: {spec['pypi_json']}")
    request = Request(
        spec["pypi_json"],
        headers={"Accept": "application/json", "User-Agent": "CastleArq-Desktop-Installer/0.2.0"},
    )
    try:
        with opener.open(request, timeout=NETWORK_TIMEOUT_SECONDS) as response:
            if response.status != 200:
                raise ValueError(f"PyPI devolvió HTTP {response.status} al consultar {spec['distribution']}.")
            document = json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, ssl.SSLError, OSError) as error:
        raise ValueError(
            f"Error de red al comprobar disponibilidad de {spec['distribution']} {spec['version']} en PyPI: {error}"
        ) from error
    except ValueError as error:
        raise ValueError(f"Respuesta inválida de PyPI para {spec['distribution']}: {error}") from error

    info = document.get("info") or {}
    if info.get("version") != spec["version"]:
        raise ValueError(
            f"PyPI informó una versión inesperada para {spec['distribution']}: {info.get('version')!r}"
        )
    matches = [u for u in (document.get("urls") or ()) if isinstance(u, dict) and u.get("filename") == spec["filename"]]
    if len(matches) != 1:
        raise ValueError(
            f"El artefacto exacto {spec['filename']} no está disponible en PyPI para {spec['distribution']} {spec['version']}."
        )
    item = matches[0]
    if item.get("yanked"):
        raise ValueError(f"El artefacto {spec['filename']} figura como retirado (yanked) en PyPI.")
    url = item.get("url") or ""
    parsed_url = urlparse(url)
    if parsed_url.scheme != "https" or parsed_url.hostname != "files.pythonhosted.org" or not parsed_url.path.startswith("/packages/"):
        raise ValueError(f"URL de descarga fuera del host oficial de PyPI: {url!r}")
    remote_sha = ((item.get("digests") or {}).get("sha256") or "").lower()
    if remote_sha != spec["sha256"]:
        raise ValueError(
            f"El SHA-256 publicado por PyPI para {spec['filename']} ({remote_sha}) no coincide con el hash fijado."
        )
    if item.get("size") != spec["size"]:
        raise ValueError(
            f"El tamaño publicado por PyPI para {spec['filename']} ({item.get('size')}) no coincide con {spec['size']} B."
        )
    return url


def download_verified_wheel(opener, url, dest_dir, spec):
    """Download one pinned wheel atomically, enforcing size, SHA-256 and wheel tag verification before commit."""
    dest_path = dest_dir / spec["filename"]
    fd, part_name = tempfile.mkstemp(dir=dest_dir, prefix=f".{spec['filename']}.", suffix=".part")
    part_path = Path(part_name)
    hasher = hashlib.sha256()
    received = 0
    request = Request(url, headers={"User-Agent": "CastleArq-Desktop-Installer/0.2.0"})
    try:
        try:
            with opener.open(request, timeout=NETWORK_TIMEOUT_SECONDS) as stream, os.fdopen(fd, "wb") as out:
                fd = None
                if stream.status != 200:
                    raise ValueError(f"Descarga fallida con HTTP {stream.status} para {spec['filename']}.")
                while True:
                    chunk = stream.read(256 * 1024)
                    if not chunk:
                        break
                    received += len(chunk)
                    if received > spec["size"]:
                        raise ValueError(
                            f"Descarga abortada: {spec['filename']} superó el tamaño autorizado ({spec['size']} B)."
                        )
                    hasher.update(chunk)
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
        except (HTTPError, URLError, TimeoutError, ssl.SSLError, OSError) as error:
            raise ValueError(
                f"Error de red durante la descarga de {spec['filename']} desde PyPI: {error}"
            ) from error
        if received != spec["size"]:
            raise ValueError(
                f"Descarga incompleta de {spec['filename']}: recibidos {received} B de {spec['size']} B."
            )
        if hasher.hexdigest() != spec["sha256"]:
            raise ValueError(
                f"Verificación SHA-256 fallida tras descargar {spec['filename']}: {hasher.hexdigest()} != {spec['sha256']}"
            )
        os.chmod(part_path, 0o600)
        os.replace(part_path, dest_path)
        validate_qt_wheel_file(dest_path, spec)
    except BaseException:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        part_path.unlink(missing_ok=True)
        raise


def acquire_qt_wheels(cache_root, local_wheels_dir=None):
    """Obtain and strictly verify PySide6-Essentials 6.12.0 and shiboken6 6.12.0 wheels."""
    authorized_names = {spec["filename"] for spec in QT_WHEELS}
    if local_wheels_dir is not None:
        source_dir = local_wheels_dir.resolve()
        if not source_dir.is_dir() or local_wheels_dir.is_symlink():
            raise ValueError(f"Directorio de wheels Qt inválido: {local_wheels_dir}")
        unexpected = sorted(
            entry.name for entry in source_dir.iterdir()
            if entry.name.endswith(".whl") and entry.name not in authorized_names
        )
        if unexpected:
            raise ValueError(
                "Se rechazaron wheels no autorizados o de versión/plataforma incompatible: "
                + ", ".join(unexpected)
            )
        for spec in QT_WHEELS:
            validate_qt_wheel_file(source_dir / spec["filename"], spec)
        return source_dir

    wheels_cache = cache_root / "qt-wheels"
    wheels_cache.mkdir(parents=True, mode=0o700, exist_ok=True)
    # Clean any stale partial files left by an interrupted previous attempt.
    for entry in list(wheels_cache.iterdir()):
        if entry.name.startswith(".") and entry.name.endswith(".part"):
            if entry.is_symlink() or not entry.is_file():
                raise ValueError(f"Entrada temporal insegura en caché de wheels: {entry}")
            entry.unlink(missing_ok=True)

    opener = None
    for spec in QT_WHEELS:
        cached = wheels_cache / spec["filename"]
        if os.path.lexists(cached):
            if cached.is_symlink():
                raise ValueError(f"Enlace simbólico rechazado en caché de wheels: {cached}")
            try:
                validate_qt_wheel_file(cached, spec)
                print(f"Reutilizado wheel verificado en caché: {spec['filename']}")
                continue
            except ValueError:
                cached.unlink(missing_ok=True)
        if opener is None:
            opener = _https_opener()
        print(f"Comprobando y descargando desde PyPI: {spec['distribution']}=={spec['version']}…")
        url = resolve_pypi_artifact(opener, spec)
        download_verified_wheel(opener, url, wheels_cache, spec)
        print(f"Verificado SHA-256: {spec['filename']} ({spec['sha256']})")
    return wheels_cache


def locations():
    home = Path(os.environ["HOME"])
    if not home.is_absolute():
        raise ValueError("HOME debe ser absoluto.")

    def xdg(key, default):
        value = Path(os.environ.get(key, ""))
        return value if value.is_absolute() else home / default

    shared = xdg("XDG_DATA_HOME", ".local/share")
    return {
        "data": shared / NAME,
        "config": xdg("XDG_CONFIG_HOME", ".config") / NAME,
        "cache": xdg("XDG_CACHE_HOME", ".cache") / NAME,
        "state": xdg("XDG_STATE_HOME", ".local/state") / NAME,
        "executable": xdg("XDG_BIN_HOME", ".local/bin") / NAME,
        "shortcut": shared / "applications" / f"{NAME}.desktop",
    }


def exists(path):
    return os.path.lexists(path)


def save(path, content, mode=0o600, *, replace=False):
    """Publish a complete regular file and avoid overwriting unmanaged paths."""
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.") as stream:
        stream.write(content.encode())
        stream.flush()
        os.fchmod(stream.fileno(), mode)
        if replace:
            stage = Path(stream.name + ".new")
            os.link(stream.name, stage)
            try:
                os.replace(stage, path)
            finally:
                stage.unlink(missing_ok=True)
        else:
            os.link(stream.name, path)


def check_file(path, expected, allow_missing=False):
    if not exists(path) and allow_missing:
        return
    if path.is_symlink() or not path.is_file() or path.read_bytes() != expected.encode():
        raise ValueError(f"El archivo existente no pertenece al instalador: {path}")


def desktop_value(value):
    return value.replace("\\", "\\\\")


def accesses(paths, app):
    executable = str(paths["executable"])
    quoted = "".join("\\" + char if char in '\\"$`' else char for char in executable)
    command = desktop_value('"' + quoted.replace("%", "%%") + '"')
    icon = desktop_value(str(app / "branding/castlearq-icon-dark.svg"))
    launch = shlex.quote(str(app / "launch.sh"))
    return {
        paths["executable"]: (f'#!/usr/bin/env bash\nexec {launch} "$@"\n', 0o700),
        paths["shortcut"]: (
            "[Desktop Entry]\nType=Application\nName=CastleArq Desktop\n"
            "Comment=Modelos de lenguaje locales\n"
            f"Exec={command}\nIcon={icon}\nTerminal=false\nCategories=Utility;\n",
            0o644,
        ),
    }


def prepare_data(paths):
    data, config, cache, state = (paths[key] for key in ("data", "config", "cache", "state"))
    for directory in (
        data / "datos" / NAME, config / "castlearq", cache, state / "home/intel",
        state / "tmp", state / "identity", state / "bindings", state / "descriptions",
    ):
        directory.mkdir(parents=True, exist_ok=True)

    settings = config / "castlearq/config.toml"
    if not exists(settings):
        store = json.dumps(str(data / "models"), ensure_ascii=False)
        save(settings, f"[models]\ndirectory = {store}\n")
    with settings.open("rb") as stream:
        tomllib.load(stream)
    telemetry = state / "home/intel/openvino_telemetry"
    if not exists(telemetry):
        save(telemetry, "0\n")


def verify_install(app):
    run = app / "desktop-env/bin/python"
    code = """
import sys
from importlib.metadata import version
from pathlib import Path
from castlearq_desktop.core.private_core import CANDIDATE_SEAL, verify_candidate
app = Path(sys.argv[1])
verify_candidate(app / 'core-pin.json', CANDIDATE_SEAL, str(app / 'core-env/bin/python'))
assert version('PySide6-Essentials') == '6.12.0'
assert version('shiboken6') == '6.12.0'
assert version('castlearq-desktop') == '0.2.0'
"""
    subprocess.run([run, "-I", "-B", "-c", code, app], check=True)
    plugin = app / "desktop-env/lib/python3.14/site-packages/PySide6/Qt/plugins/platforms/libqxcb.so"
    result = subprocess.check_output(["ldd", plugin], text=True)
    if "not found" in result:
        raise ValueError(f"Faltan bibliotecas de Qt/xcb:\n{result}")


def finish_store(app):
    result = subprocess.check_output([app / "launch.sh", "--preparar-almacen"], text=True)
    report = json.loads(result)
    store = Path(report["payload"]["path"])
    store.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile(dir=store):
        pass
    print(f"Almacén escribible: {store}")


def add_runtime(archive, app):
    runtime = app / "runtime"
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != LLAMA_SHA256:
            raise ValueError("El archivo llama.cpp no coincide con el SHA-256 oficial de b10666 Vulkan x86_64.")
        stream.seek(0)
        runtime.mkdir()
        with tarfile.open(fileobj=stream, mode="r:gz") as source:
            source.extractall(runtime, filter="data")
    (launcher,) = runtime.rglob("llama")
    if launcher.is_symlink() or not launcher.is_file() or not os.access(launcher, os.X_OK):
        raise ValueError("El archivo oficial no contiene un lanzador llama ejecutable.")
    linked = subprocess.check_output(["ldd", launcher], text=True)
    vulkan = subprocess.check_output(["ldd", launcher.parent / "libggml-vulkan.so"], text=True)
    if "not found" in linked or "not found" in vulkan:
        raise ValueError(f"Faltan bibliotecas de llama.cpp/Vulkan:\n{linked}\n{vulkan}")
    return launcher


def build(bundle, paths, app, args):
    prepare_data(paths)
    qt_wheels_dir = acquire_qt_wheels(paths["cache"], args.qt_wheels_dir)
    with tarfile.open(bundle / "inputs/desktop-source.tar.gz", "r:gz") as source:
        source.extractall(app, filter="data")
    tools = app / "tools"
    tools.mkdir()
    for name in ("rebuild-audited.sh", "seal_core.py"):
        shutil.copyfile(bundle / "packaging" / name, tools / name)
    branding = app / "branding"
    branding.mkdir()
    shutil.copyfile(bundle / "inputs/castlearq-icon-dark.svg", branding / "castlearq-icon-dark.svg")
    for name in ("launch.sh", "install.py"):
        shutil.copyfile(bundle / "packaging" / name, app / name)
    (app / "launch.sh").chmod(0o700)
    runtime = add_runtime(args.llama_archive, app) if args.llama_archive else app / "runtime/llama"
    profile = dict(paths, runtime=runtime)
    save(app / "ubicaciones.sh", "".join(f"{key}={shlex.quote(str(value))}\n" for key, value in profile.items()))
    save(app / "ubicaciones.json", json.dumps({key: str(value) for key, value in paths.items()}) + "\n")
    subprocess.run(
        [
            "bash",
            tools / "rebuild-audited.sh",
            bundle / "inputs",
            "openvino" if args.openvino else "base",
            qt_wheels_dir,
        ],
        check=True,
    )
    verify_install(app)
    finish_store(app)


def transact(bundle, paths, args):
    data = paths["data"]
    app = data / "app"
    journal = data / ".instalador-castlearq-v1.json"
    entries = accesses(paths, app)
    expected_paths = {key: str(value) for key, value in paths.items()}
    previous = None
    if exists(journal):
        if journal.is_symlink() or not journal.is_file():
            raise ValueError(f"Registro de instalación incompatible: {journal}")
        previous = json.loads(journal.read_text())
        if previous["paths"] != expected_paths or previous["status"] not in ("pending", "active", "removing"):
            raise ValueError("El registro pertenece a otra instalación o configuración XDG.")
        if exists(app) and (app.is_symlink() or not app.is_dir()):
            raise ValueError(f"Ruta de aplicación incompatible: {app}")
    elif exists(app) or exists(data / ".instalacion-castlearq") or any(map(exists, entries)):
        raise ValueError("Hay una instalación o acceso ajeno en las rutas de destino.")

    if args.uninstall or (previous and previous["status"] == "removing"):
        if previous:
            for path, (content, _) in entries.items():
                check_file(path, content, allow_missing=True)
            if previous["status"] != "removing":
                save(journal, json.dumps(dict(previous, status="removing")), replace=True)
            for path in entries:
                path.unlink(missing_ok=True)
            if app.is_dir():
                shutil.rmtree(app)
            journal.unlink()
        if args.uninstall:
            print("Se conservaron el almacén, las conversaciones, las preferencias y el estado.")
            return
        previous = None

    profile = {
        "paths": expected_paths,
        "bundle": digest(bundle / "SHA256SUMS"),
        "openvino": args.openvino,
        "llama": bool(args.llama_archive),
    }
    if previous:
        if {key: previous[key] for key in profile} != profile:
            raise ValueError("Perfil distinto. Desinstala la versión anterior antes de cambiar el paquete o los runtimes.")
        for path, (content, _) in entries.items():
            check_file(path, content, allow_missing=previous["status"] == "pending")
        if previous["status"] == "active":
            verify_install(app)
            print(f"Instalación verificada: {paths['executable']}")
            return
        if app.is_dir():
            shutil.rmtree(app)
    else:
        save(journal, json.dumps(dict(profile, status="pending")))

    app.mkdir()
    build(bundle, paths, app, args)
    for path, (content, mode) in entries.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        if not exists(path):
            save(path, content, mode)
        else:
            check_file(path, content)
    checker = shutil.which("desktop-file-validate")
    if checker:
        subprocess.run([checker, paths["shortcut"]], check=True)
    save(journal, json.dumps(dict(profile, status="active")), replace=True)
    print(f"Instalado: {paths['executable']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openvino", action="store_true", help="Instala el SDK opcional acreditado.")
    parser.add_argument("--llama-archive", type=Path, help="Archivo oficial b10666 Vulkan x86_64 ya descargado.")
    parser.add_argument(
        "--qt-wheels-dir",
        type=Path,
        help="Directorio local opcional con los wheels oficiales exactos de PySide6-Essentials 6.12.0 y shiboken6 6.12.0.",
    )
    parser.add_argument("--uninstall", action="store_true", help="Quita el software y conserva los datos.")
    args = parser.parse_args()
    if args.uninstall and (args.openvino or args.llama_archive or args.qt_wheels_dir):
        parser.error("--uninstall se usa sin opciones de runtime o wheels")

    if sys.platform != "linux" or platform.machine() != "x86_64" or sys.version_info[:2] != (3, 14):
        raise ValueError("Se requiere Linux x86_64 y CPython 3.14.")
    if os.getuid() == 0:
        raise ValueError("Ejecuta el instalador con tu cuenta de usuario.")
    os.umask(0o077)
    for key in ("LD_LIBRARY_PATH", "LD_PRELOAD", "PYTHONHOME", "PYTHONPATH"):
        os.environ.pop(key, None)
    here = Path(__file__).resolve().parent
    installed = here / "ubicaciones.json"
    if args.uninstall and installed.is_file():
        paths = {key: Path(value) for key, value in json.loads(installed.read_text()).items()}
        if here != paths["data"] / "app":
            raise ValueError("Este desinstalador no pertenece al destino registrado.")
    else:
        paths = locations()
    for path in paths.values():
        if not path.is_absolute() or ".." in path.parts or any(ord(char) < 32 for char in str(path)):
            raise ValueError(f"Ruta de instalación inválida: {path!s}")
    data = paths["data"]
    if args.uninstall and not exists(data):
        return
    data.mkdir(parents=True, exist_ok=True)
    lock = os.open(data, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        transact(here.parent, paths, args)
    finally:
        os.close(lock)


if __name__ == "__main__":
    try:
        main()
    except BlockingIOError:
        print("Cierra CastleArq Desktop o espera a que termine el instalador.", file=sys.stderr)
        sys.exit(75)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"CastleArq Desktop: {error}", file=sys.stderr)
        sys.exit(1)
