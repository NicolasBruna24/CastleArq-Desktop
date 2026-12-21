# SPDX-License-Identifier: Apache-2.0
"""Rebind a known DEB profile only to the launcher-verified package."""
from dataclasses import replace
import os
from pathlib import Path
import re
import subprocess

from .gguf_profile import PLUGIN_NAME, SERVER_NAME, validate_profile

_PREVIOUS = re.compile(
    r"/usr/lib/castlearq-desktop/(?:0\.2\.0\+deb\.1-[123]|0\.2\.1~exp[1-9][0-9]*-[1-9][0-9]*)"
    r"~ubuntu26\.(?:04|10)\.[1-9][0-9]*/runtime/llama\.cpp"
)

# Use the exact Core verifier used for session startup. No model or listener.
_PROBE = """
from pathlib import Path
import sys
from castlearq.runtime_artifact_observer import LlamaServerLoadObserver, ServerVulkanTarget
server, digest, device, bdf, icd, plugin = sys.argv[1:]
target = ServerVulkanTarget(device, bdf, Path(icd), plugin)
LlamaServerLoadObserver(server, digest, vulkan_target=target)
"""


def _intel_devices():
    devices = []
    for node in Path("/sys/class/drm").glob("renderD[0-9]*"):
        pci = (node/"device").resolve(strict=True)
        if (pci/"vendor").read_text().strip() == "0x8086":
            devices.append(pci.name)
    return devices


def _probe(python, profile):
    # b10666 may omit PCI in --list-devices. Never infer by ordinal
    # across multiple Intel GPUs. Core rechecks the actual BDF at load.
    if _intel_devices() != [profile.pci_bdf]:
        return False
    result = subprocess.run(
        [python, "-IB", "-c", _PROBE, profile.server_executable, profile.server_sha256,
         profile.device, profile.pci_bdf, profile.icd_path, profile.plugin_sha256],
        env={"HOME": os.environ["HOME"], "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
             "MESA_SHADER_CACHE_DISABLE": "true"},
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=20,
    )
    return result.returncode == 0


def migrate(store, profile, pin):
    root = Path(pin["python"]).parents[2]
    runtime = root / "runtime/llama.cpp"
    if profile is None or profile.runtime_dir == str(runtime):
        return profile
    # Never access the old files. Existing hashes must match both the seal
    # and the current bytes. A runtime upgrade needs explicit reconfirmation.
    if (not _PREVIOUS.fullmatch(profile.runtime_dir)
            or profile.server_executable != profile.runtime_dir + "/" + SERVER_NAME):
        raise ValueError("La configuración anterior no corresponde a una revisión reconocida.")
    candidate = replace(profile, runtime_dir=str(runtime), server_executable=str(runtime / SERVER_NAME))
    for name, digest in ((SERVER_NAME, profile.server_sha256), (PLUGIN_NAME, profile.plugin_sha256)):
        if pin["files"].get("runtime/llama.cpp/" + name) != digest:
            raise ValueError("Cambió el motor Vulkan. Verifica la nueva versión antes de activarla.")
    issues = validate_profile(candidate)
    if issues:
        raise ValueError(issues[0])
    if not _probe(pin["python"], candidate):
        raise ValueError("No se pudo confirmar el motor y la GPU Intel original en PCI " + profile.pci_bdf + ".")
    if store.load() != profile:
        raise ValueError("La configuración Vulkan cambió durante la verificación.")
    store.save(candidate)
    return candidate
