"""Recursive audit of the castlearq-desktop linux-x86_64 tarball to verify zero redistributed Qt/PySide6/Shiboken6 binaries or wheels."""
from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import tarfile
import zipfile
from pathlib import Path

FORBIDDEN_PATH_PATTERNS = (
    re.compile(r"(^|/)PySide6(/|$)", re.IGNORECASE),
    re.compile(r"(^|/)pyside6_essentials[^/]*\.dist-info(/|$)", re.IGNORECASE),
    re.compile(r"(^|/)pyside6[^/]*\.whl$", re.IGNORECASE),
    re.compile(r"(^|/)shiboken6(/|$)", re.IGNORECASE),
    re.compile(r"(^|/)shiboken6[^/]*\.dist-info(/|$)", re.IGNORECASE),
    re.compile(r"(^|/)shiboken6[^/]*\.whl$", re.IGNORECASE),
    re.compile(r"(^|/)libQt[0-9]", re.IGNORECASE),
    re.compile(r"(^|/)libpyside", re.IGNORECASE),
    re.compile(r"(^|/)libshiboken", re.IGNORECASE),
    re.compile(r"(^|/)libqxcb\.so", re.IGNORECASE),
    re.compile(r"\.qml$", re.IGNORECASE),
    re.compile(r"\.qm$", re.IGNORECASE),
)

ELF_MAGIC = b"\x7fELF"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def inspect_archive_bytes(
    data: bytes,
    container_chain: str,
    stats: dict,
) -> None:
    lower = container_chain.lower()
    if lower.endswith((".tar.gz", ".tgz", ".tar")):
        mode = "r:gz" if lower.endswith((".tar.gz", ".tgz")) else "r:"
        with tarfile.open(fileobj=io.BytesIO(data), mode=mode) as tf:
            for member in tf.getmembers():
                full_path = f"{container_chain}::{member.name}"
                stats["total_entries_inspected"] += 1
                check_entry_name(full_path, member.name, stats)
                if not member.isfile():
                    continue
                extracted = tf.extractfile(member)
                assert extracted is not None
                payload = extracted.read()
                inspect_payload(full_path, member.name, payload, stats)
    elif lower.endswith((".whl", ".zip")):
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            for info in zf.infolist():
                full_path = f"{container_chain}::{info.filename}"
                stats["total_entries_inspected"] += 1
                check_entry_name(full_path, info.filename, stats)
                if info.is_dir():
                    continue
                payload = zf.read(info.filename)
                inspect_payload(full_path, info.filename, payload, stats)


def check_entry_name(full_path: str, rel_name: str, stats: dict) -> None:
    for pattern in FORBIDDEN_PATH_PATTERNS:
        if pattern.search(rel_name):
            stats["forbidden_matches"].append({"path": full_path, "pattern": pattern.pattern})


def inspect_payload(full_path: str, rel_name: str, payload: bytes, stats: dict) -> None:
    is_elf = payload[:4] == ELF_MAGIC
    is_so = ".so" in Path(rel_name).name
    if is_elf or is_so:
        top_archive = full_path.split("::")[1] if "::" in full_path else full_path
        record = {
            "path": full_path,
            "size": len(payload),
            "is_elf": is_elf,
            "sha256": sha256_bytes(payload),
        }
        stats["native_binaries"].append(record)
        # Only openvino-python.tar.gz may contain native .so/ELF files (OpenVINO + NumPy).
        if not top_archive.endswith("inputs/openvino-python.tar.gz"):
            stats["unexpected_native_binaries"].append(record)
        lower_name = Path(rel_name).name.lower()
        if any(token in lower_name for token in ("qt", "pyside", "shiboken", "qxcb")):
            stats["forbidden_matches"].append({"path": full_path, "pattern": "native_qt_binary"})

    lower_rel = rel_name.lower()
    if lower_rel.endswith((".tar.gz", ".tgz", ".tar", ".whl", ".zip")):
        stats["nested_archives_inspected"].append(
            {"path": full_path, "size": len(payload), "sha256": sha256_bytes(payload)}
        )
        inspect_archive_bytes(payload, full_path, stats)


def main() -> int:
    if len(sys.argv) < 2:
        print("Uso: auditar_ausencia_qt.py <paquete.tar.gz> [salida.json]", file=sys.stderr)
        return 2
    tar_path = Path(sys.argv[1]).resolve()
    out_path = Path(sys.argv[2]).resolve() if len(sys.argv) >= 3 else None

    raw = tar_path.read_bytes()
    stats: dict = {
        "package": str(tar_path),
        "package_size_bytes": len(raw),
        "package_size_mib": round(len(raw) / (1024 * 1024), 4),
        "package_sha256": sha256_bytes(raw),
        "previous_package_size_bytes": 179471428,
        "previous_package_size_mib": round(179471428 / (1024 * 1024), 4),
        "delta_bytes": len(raw) - 179471428,
        "delta_mib": round((len(raw) - 179471428) / (1024 * 1024), 4),
        "reduction_percent": round((179471428 - len(raw)) / 179471428 * 100.0, 2),
        "total_entries_inspected": 0,
        "nested_archives_inspected": [],
        "native_binaries_count": 0,
        "native_binaries": [],
        "unexpected_native_binaries": [],
        "forbidden_matches": [],
        "verdict": "PENDING",
    }

    inspect_archive_bytes(raw, tar_path.name, stats)
    stats["native_binaries_count"] = len(stats["native_binaries"])
    # Keep summary concise while preserving full verification counts and any anomalies.
    openvino_binaries = [
        b["path"] for b in stats["native_binaries"]
        if "inputs/openvino-python.tar.gz::" in b["path"]
    ]
    stats["openvino_native_binaries_count"] = len(openvino_binaries)
    stats["non_openvino_native_binaries_count"] = (
        stats["native_binaries_count"] - len(openvino_binaries)
    )
    # Trim the large OpenVINO binary list in JSON to keep evidence compact & readable, keeping sample + counts
    stats["openvino_native_binaries_sample"] = openvino_binaries[:10]
    del stats["native_binaries"]

    passed = (
        len(stats["forbidden_matches"]) == 0
        and len(stats["unexpected_native_binaries"]) == 0
        and stats["non_openvino_native_binaries_count"] == 0
    )
    stats["verdict"] = "PASS" if passed else "FAIL"

    rendered = json.dumps(stats, ensure_ascii=False, indent=2) + "\n"
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
