#!/usr/bin/python3.14 -IBS
"""Rootless verification of the real archive and a disposable extraction."""
import csv

import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tarfile
import tempfile
from unittest.mock import patch

def reject(call):
    try:
        call()
    except (ValueError, OSError):
        return
    raise AssertionError("unexpected acceptance")


def test_archive(deb):
    names = set()
    with subprocess.Popen(["dpkg-deb","--fsys-tarfile",deb], stdout=subprocess.PIPE) as proc:
        with tarfile.open(fileobj=proc.stdout, mode="r|") as archive:
            for member in archive:
                name = member.name.removeprefix("./")
                assert name not in names and member.uid == member.gid == 0
                names.add(name)
                assert name in (".", "usr") or name.startswith("usr/")
                assert ".." not in Path(name).parts
                assert member.isfile() or member.isdir() or member.issym()
                if member.issym():
                    assert (member.linkname == "/usr/bin/python3.14" and name.endswith("/core-env/bin/python")
                            or ("/runtime/llama.cpp/" in name and Path(member.linkname).name == member.linkname))
                else:
                    assert not member.mode & 0o6022
        proc.stdout.read()
        assert proc.wait() == 0
    assert not any(s.endswith((".gguf",".pth",".pyc")) for s in names)
    assert "usr/bin/castlearq-desktop" in names and "usr/bin/castlearq" not in names
    print("Archive",len(names),"entries: safe paths, root ownership, modes and links")


def main(deb):
    test_archive(deb)
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        subprocess.run(["dpkg-deb","-R",deb,stage],check=True)
        assert {p.name for p in (stage/"DEBIAN").iterdir()} == {"control","md5sums"}
        subprocess.run(["md5sum","--check","--strict","--quiet","DEBIAN/md5sums"],cwd=stage,check=True)
        script = stage/"usr/bin/castlearq-desktop"
        launch = runpy.run_path(str(script))
        pin = launch["verify"]()
        pkg = launch["ROOT"]
        assert pin["version"]=="0.10.0+deb.3"
        assert pin["desktop"] == "0.2.1.dev1" and pin["source"] == "DEB-07"
        import xml.etree.ElementTree as ET
        name = "dev.nicobrunaf.CastleArq"
        xml = stage/f"usr/share/metainfo/{name}.metainfo.xml"
        subprocess.run(["appstreamcli", "validate", "--no-net", xml],check=True)
        metadata = ET.parse(xml).getroot()
        assert metadata.findtext("metadata_license") == "CC0-1.0"
        assert metadata.findtext("project_license") == "Apache-2.0"
        assert metadata.findtext("developer/name") == "Nicolás Bruna"
        assert metadata.findtext("icon") == metadata.findtext("id") == name
        assert metadata.findtext("launchable") == name+".desktop"
        shortcut = stage/f"usr/share/applications/{name}.desktop"
        assert "Icon="+name in shortcut.read_text().splitlines()
        assert (stage/f"usr/share/icons/hicolor/scalable/apps/{name}.svg").read_bytes() == (pkg/"desktop/castlearq_desktop/assets/castlearq-icon-dark.svg").read_bytes()
        # A changed OS package revision remains acceptable when the new binary
        # belongs to the trusted installation. A dpkg mismatch must be fatal.
        with patch.object(subprocess, "check_output", side_effect=["install ok installed",""]):
            launch["system_python"]()
        with patch.object(subprocess, "check_output", side_effect=["install ok installed","??5??????   /usr/bin/python3.14\n"]):
            reject(launch["system_python"])
        with patch.object(subprocess, "check_output",return_value="deinstall ok config-files"):
            reject(launch["system_python"])
        print("dpkg integrity: installed, changed file and missing package scenarios OK")
        runtime = pkg/"runtime/llama.cpp"
        table = stage/"usr/share/doc/castlearq-desktop/b10666.tsv"
        with table.open() as f:
            rows = {r["archivo"]:r for r in csv.DictReader(f,delimiter="\t") if r["seleccion"]=="incluir"}
        assert len(rows)==42 and set(rows)=={p.name for p in runtime.iterdir()}
        elf=cpu=0
        for name,row in rows.items():
            item=runtime/name
            if row["tipo"]=="enlace":
                assert str(item.readlink())==row["sha256_o_destino"] and item.resolve(strict=True).parent==runtime
                continue
            assert launch["digest"](item)==row["sha256_o_destino"]
            if row["tipo"]!="ELF64":
                continue
            elf+=1
            cpu+=name.startswith("libggml-cpu-")
            dynamic=subprocess.check_output(["readelf","-W","-d",item],text=True)
            assert re.findall(r"\(NEEDED\).*?\[(.*?)\]",dynamic)==row["DT_NEEDED"].split(",")
            assert "[$ORIGIN]" in dynamic
            linkage=subprocess.check_output(["ldd","-r",item],text=True,stderr=subprocess.STDOUT)
            assert "not found" not in linkage and "undefined symbol" not in linkage
            for linked in row["DT_NEEDED"].split(","):
                if linked in rows:
                    assert str(runtime/linked) in linkage
        assert elf==31 and cpu==14
        print("42 runtime entries, 31 ELF, 14 CPU plugins: pinned bytes, links and relocations OK")
        for item in [pkg/"core-pin.json",next((pkg/"artifacts").glob("*.whl")),
                     pkg/"core-env/pyvenv.cfg",pkg/"desktop/castlearq_desktop/app.py",
                     pkg/"core-env/lib/python3.14/site-packages/castlearq/api.py",
                     runtime/"libggml-vulkan.so"]:
            original=item.read_bytes()
            item.write_bytes(original+b"!")
            reject(launch["verify"])
            item.write_bytes(original)
        extra=pkg/"core-env/lib/python3.14/site-packages/extra.pth"
        extra.touch()
        reject(launch["verify"])
        extra.unlink()
        python=pkg/"core-env/bin/python"
        python.unlink()
        python.symlink_to("/usr/bin/python3")
        reject(launch["verify"])
        print("Altered pin, wheel, venv, Desktop, Core, Vulkan, extra .pth and interpreter link rejected")
    print("Package checks passed")


if __name__ == "__main__":
    assert __debug__ and sys.flags.isolated and os.getuid()!=0
    os.environ["LC_ALL"]="C"
    main(Path(sys.argv[1]).resolve())
