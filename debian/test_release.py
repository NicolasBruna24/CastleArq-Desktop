# SPDX-License-Identifier: Apache-2.0
"""Check extracted payloads against the exp1-1 control and the authorized input."""
from pathlib import Path
import csv
import hashlib
import json
import re
import sys
import tarfile
import zlib

HERE = Path(__file__).resolve().parent
def digest(b):
    return hashlib.sha256(b).hexdigest()

def gzip_payloads(raw):
    for m in re.finditer(bytes.fromhex("1f8b08"), raw):
        stream = zlib.decompressobj(31)
        try:
            data = stream.decompress(raw[m.start():], 32_000_000)
        except zlib.error:
            continue
        if stream.eof:
            yield data

def inventory(path):
    return {p.relative_to(path): p.readlink() if p.is_symlink() else digest(p.read_bytes())
            for p in path.rglob("*") if not p.is_dir()}

def check(old, new, archive):
    assert __debug__
    def root(stage):
        candidate, = (stage/"usr/lib/castlearq-desktop").iterdir()
        return candidate
    a, b = root(old), root(new)
    assert a.name == "0.2.1~exp1-1~ubuntu26.10.1" and b.name == "0.2.1~exp1-2~ubuntu26.10.1"
    before, after = inventory(a), inventory(b)
    assert set(before) == set(after)
    changes = {str(k) for k in before if before[k] != after[k]}
    expected = {"core-pin.json", "core-env/desktop-private"}
    assert len(changes - expected) == 31 and expected <= changes
    assert all(k.startswith("runtime/llama.cpp/") for k in changes - expected)
    print("Unchanged Core, wheel, Desktop, packaging, links and license. Changed 31 ELF + PIN + private marker.")
    for name in ("applications","icons","metainfo"):
        assert inventory(old/"usr/share"/name) == inventory(new/"usr/share"/name)
    pin = json.loads((b/"core-pin.json").read_bytes())
    assert digest(archive.read_bytes()) == pin["runtime_sha256"] == "97fb9fe4d1a6d98dd7d297e148c6d99100d8c8f5b86147eb992d9f8fa039751c"
    doc = new/"usr/share/doc/castlearq-desktop"
    runtime = b/"runtime/llama.cpp"
    with tarfile.open(archive) as tar:
        for p in runtime.iterdir():
            m = tar.getmember("llama-b10666-no-ui/llama.cpp/"+p.name)
            if p.is_symlink():
                assert m.issym() and m.linkname == str(p.readlink())
            else:
                assert m.isfile() and tar.extractfile(m).read() == p.read_bytes()
        for name in ("nativos.tsv","llama-b10666.NOTICES"):
            assert tar.extractfile("llama-b10666-no-ui/doc/"+name).read() == (doc/name).read_bytes()
    notices = (doc/"llama-b10666.NOTICES").read_bytes()
    with (doc/"nativos.tsv").open() as f:
        credits = list(csv.DictReader(f, delimiter="\t"))
    assert len(credits) == 24
    for credit in credits:
        offset = int(credit["offset"])
        assert digest(notices[offset:offset+int(credit["bytes"])]) == credit["sha256_extracto"]
    copyright_text = (doc/"copyright").read_bytes()
    for path in (doc/"ORIGIN",doc/"llama-b10666.NOTICES",HERE.parent/"LICENSE",
                 HERE.parent/"licencias/GPL-3",HERE.parent/"licencias/LGPL-3",
                 *(b/"desktop/packaging-26.3.dist-info/licenses").glob("LICENSE*")):
        assert path.read_bytes() in copyright_text, path
    print("42 authorized entries, notices x24, Apache, packaging and Qt texts OK")
    ui = list(gzip_payloads((a/"runtime/llama.cpp/libllama-server-impl.so").read_bytes()))
    with (HERE/"motor/web.tsv").open() as f:
        expected = sorted(x["sha256"] for x in csv.DictReader(f, delimiter="\t"))
    assert len(ui) == 70 and sorted(map(digest,ui)) == expected
    for p in new.rglob("*"):
        if not p.is_file() or p.is_symlink():
            continue
        raw = p.read_bytes()
        assert all(x not in raw for x in ui), p
        for data in gzip_payloads(raw):
            assert not raw.startswith(b"\x7fELF") and all(x not in data for x in ui), p
    print("70 exp1-1 embedded resources recovered, none found in exp1-2, zero gzip streams in ELF")

if __name__ == "__main__":
    check(*map(Path,sys.argv[1:]))
