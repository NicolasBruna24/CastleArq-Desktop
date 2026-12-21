#!/usr/bin/python3.14 -IBS
# SPDX-License-Identifier: Apache-2.0
"""Offline binary DEB assembly from two source trees and pinned upstream inputs."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
DESKTOP = HERE.parent
APP = "dev.nicobrunaf.CastleArq"
CORE = "0.10.0+deb.3"
GUI = "0.2.1.dev1"
EPOCH = "1797724800"
LLAMA = "motor-b10666-no-ui-amd64.tar.gz"


def check(ok, detail):
    if not ok:
        raise ValueError(detail)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def checked(path, sha):
    check(digest(path) == sha, f"Wrong digest for {path.name}")
    return path


def install_wheel(wheel, dest, *, tool=False):
    with zipfile.ZipFile(wheel) as z:
        for name in z.namelist():
            if tool and name == "distutils-precedence.pth":
                continue
            check(not Path(name).is_absolute() and ".." not in Path(name).parts
                  and not name.endswith((".pth", ".pyc")), name)
            z.extract(name, dest)


def build_wheel(source, package, version, tools, temp):
    # Avoid stale egg-info and build outputs, keep the checkouts clean.
    work = temp/package
    work.mkdir()
    for item in ("pyproject.toml", "README.md", "LICENSE"):
        if (source/item).is_file():
            shutil.copyfile(source/item, work/item)
    sub = "castlearq" if package == "castlearq" else "src/castlearq_desktop"
    shutil.copytree(source/sub, work/sub, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    target = work/"dist"
    subprocess.run([sys.executable, "-IBS", "-c",
                    "import sys; sys.path.insert(0,sys.argv[1]); from setuptools.build_meta import build_wheel; build_wheel('dist')",
                    str(tools)], cwd=work, check=True)
    wheel, = target.glob("*.whl")
    check(wheel.name == f"{package}-{version}-py3-none-any.whl", wheel)
    return wheel


def motor(inputs, dest):
    index = checked(HERE/"b10666.tsv", "ba8445168041f682f53e2b1e33c4dd7a2ed31173d89023351f6f87a882247545")
    with index.open() as f:
        table = {r["archivo"]: r for r in csv.DictReader(f, delimiter="\t")}
    archive = checked(inputs/LLAMA, "97fb9fe4d1a6d98dd7d297e148c6d99100d8c8f5b86147eb992d9f8fa039751c")
    check(archive.stat().st_size == 30337071, LLAMA)
    dest.mkdir(parents=True)
    names = set()
    docs = {"ORIGIN", "Apache-2.0", "llama-b10666.NOTICES", "nativos.tsv"}
    with tarfile.open(archive) as tar:
        for member in tar:
            if member.isdir():
                continue
            name = Path(member.name).name
            if member.name == "llama-b10666-no-ui/doc/" + name:
                check(member.isfile() and name in docs, name)
                docs.remove(name)
                if name != "ORIGIN":
                    expected = (DESKTOP/"LICENSE" if name == "Apache-2.0" else HERE/"motor"/name)
                    check(tar.extractfile(member).read() == expected.read_bytes(), name)
                continue
            check(member.name == "llama-b10666-no-ui/llama.cpp/" + name, name)
            check(name in table and name not in names, member.name)
            names.add(name)
            row = table[name]
            check(row["seleccion"] == "incluir", name)
            p = dest/name
            if row["tipo"] == "enlace":
                check(member.issym() and member.linkname == row["sha256_o_destino"], name)
                p.symlink_to(member.linkname)
            else:
                check(member.isfile(), name)
                p.write_bytes(tar.extractfile(member).read())
                checked(p, row["sha256_o_destino"])
                p.chmod(0o755 if name in ("llama", "llama-server", "llama-cli") else 0o644)
    check(not docs and names == set(table) and len(list(dest.iterdir())) == 42, "incomplete runtime")
    for p in dest.iterdir():
        check(p.resolve(strict=True).parent == dest, p.name)


def notices(root, doc, build):
    doc.mkdir(parents=True)
    source = HERE/"motor"
    for name in ("llama-b10666.NOTICES", "nativos.tsv", "ORIGIN"):
        shutil.copyfile(source/name, doc/name)
    native = (doc/"llama-b10666.NOTICES").read_bytes()
    with (doc/"nativos.tsv").open() as f:
        credits = list(csv.DictReader(f, delimiter="\t"))
    check(len(credits) == 24, "native notice count")
    for credit in credits:
        offset, size = int(credit["offset"]), int(credit["bytes"])
        check(hashlib.sha256(native[offset:offset+size]).hexdigest() ==
              credit["sha256_extracto"], credit["componente"])
    licenses = root/"desktop/packaging-26.3.dist-info/licenses"
    sections = [(source/"ORIGIN").read_bytes(), (DESKTOP/"LICENSE").read_bytes(),
                native, *((licenses/name).read_bytes() for name in
                          ("LICENSE", "LICENSE.BSD", "LICENSE.APACHE")),
                *((DESKTOP/"licencias"/name).read_bytes() for name in ("GPL-3", "LGPL-3"))]
    (doc/"copyright").write_bytes(b"\n\n".join(sections))
    shutil.copyfile(HERE/"b10666.tsv", doc/"b10666.tsv")
    (doc/"changelog.Debian").write_text(f"castlearq-desktop ({build}) UNRELEASED; urgency=medium\n\n  * Ship CastleArq build of b10666 without embedded UI, updated ABI dependencies and notices.\n\n -- Nicolás Bruna <brunafuentealba@gmail.com>  Mon, 21 Dec 2026 00:00:00 +0000\n")
    subprocess.run(["gzip", "-n9", doc/"changelog.Debian"], check=True)


def assemble(core, inputs, output, tmp, suite):
    build = f"0.2.1~exp1-2~ubuntu{suite}.1"
    tools = tmp/"tools"
    install_wheel(checked(inputs/"setuptools-84.2.1-py3-none-any.whl",
                          "ca140b45d5325a9478f880e351484f62fef15f336462e449ca0c03c873d589c2"), tools, tool=True)
    engine = build_wheel(core, "castlearq", CORE, tools, tmp)
    gui = build_wheel(DESKTOP, "castlearq_desktop", GUI, tools, tmp)
    stage = tmp/"package"
    usr = stage/"usr"
    root = usr/"lib/castlearq-desktop"/build
    wheel = root/"artifacts"/engine.name
    wheel.parent.mkdir(parents=True)
    shutil.copyfile(engine, wheel)
    env = root/"core-env"
    (env/"bin").mkdir(parents=True)
    (env/"desktop-private").write_text("DEB-07\n")
    (env/"bin/python").symlink_to("/usr/bin/python3.14")
    (env/"pyvenv.cfg").write_text("home = /usr/bin\ninclude-system-site-packages = false\nversion = 3.14\n")
    install_wheel(engine, env/"lib/python3.14/site-packages")
    install_wheel(gui, root/"desktop")
    install_wheel(checked(inputs/"packaging-26.3-py3-none-any.whl",
                          "d7193f7c8e4e93f444fde0262bf90af30e16fa0ad0ad44cb553c87339b23cd1c"), root/"desktop")
    motor(inputs, root/"runtime/llama.cpp")
    notices(root, usr/"share/doc/castlearq-desktop", build)
    icon = usr/f"share/icons/hicolor/scalable/apps/{APP}.svg"
    icon.parent.mkdir(parents=True)
    shutil.copyfile(root/"desktop/castlearq_desktop/assets/castlearq-icon-dark.svg", icon)
    shortcut = usr/f"share/applications/{APP}.desktop"
    shortcut.parent.mkdir(parents=True)
    shutil.copyfile(HERE/shortcut.name, shortcut)
    subprocess.run(["desktop-file-validate", shortcut], check=True)
    metadata = usr/f"share/metainfo/{APP}.metainfo.xml"
    metadata.parent.mkdir(parents=True)
    shutil.copyfile(HERE/metadata.name, metadata)
    subprocess.run(["appstreamcli", "validate", "--no-net", metadata], check=True)
    launcher = HERE/"launcher.py"
    manifest = root/"core-pin.json"
    data = dict(source="DEB-07", version=CORE, desktop=GUI, wheel_sha256=digest(wheel),
                core_base="4550b84f56d927dc4fa5102dbc8950d5994ffd06",
                desktop_base="f5fe20c13468a6fd26c1e8f5b7c696694d9f8762",
                runtime_sha256=digest(inputs/LLAMA),
                runtime_commit="4e97ac86ebe2c4cb8212d98d2641ad6768810896",
                files=runpy.run_path(str(launcher))["inventory"](root))
    data["tree"] = hashlib.sha256(json.dumps(data["files"], sort_keys=True).encode()).hexdigest()
    manifest.write_text(json.dumps(data, sort_keys=True, indent=2)+"\n")
    program = usr/"bin/castlearq-desktop"
    program.parent.mkdir()
    program.write_text(launcher.read_text().replace("@BUILD@", build).replace("@PIN@", digest(manifest)))
    program.chmod(0o755)
    control = stage/"DEBIAN/control"
    control.parent.mkdir()
    size = sum((p.stat().st_size+1023)//1024 for p in usr.rglob("*") if not p.is_symlink() and p.is_file())
    control.write_text((HERE/"control.in").read_text().replace("@BUILD@", build) + f"Installed-Size: {size}\n")
    with (stage/"DEBIAN/md5sums").open("w") as sums:
        for item in sorted(usr.rglob("*")):
            if not item.is_symlink() and item.is_file():
                checksum = hashlib.md5(item.read_bytes(), usedforsecurity=False).hexdigest()
                print(checksum, item.relative_to(stage), sep="  ", file=sums)
    result = output/f"castlearq-desktop_{build}_amd64.deb"
    check(not result.exists(), "Use a new output directory")
    subprocess.run(["dpkg-deb", "--root-owner-group", "-Zxz", "-z4", "--build", stage, result], check=True)
    print(result, result.stat().st_size, digest(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for field in ["core", "inputs", "output"]:
        parser.add_argument("--"+field, required=True, type=Path)
    args = parser.parse_args()
    os.umask(0o022)
    os.environ["SOURCE_DATE_EPOCH"] = EPOCH
    host = platform.freedesktop_os_release()
    check(os.getuid() != 0 and sys.version_info[:2] == (3,14) and platform.machine()=="x86_64", "Need unprivileged amd64 Python 3.14")
    check(host["ID"] == "ubuntu" and host["VERSION_ID"] == "26.10", "Unsupported Ubuntu")
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as work:
        assemble(args.core.resolve(), args.inputs.resolve(), args.output.resolve(), Path(work), host["VERSION_ID"])
