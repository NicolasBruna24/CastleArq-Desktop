# SPDX-License-Identifier: Apache-2.0
"""Opt-in Intel check, temporary XDG and extracted DEB. No model or listener."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_private import clean_home, prepare


def exercise():
    launch, pin = prepare()
    from castlearq_desktop import app
    from castlearq_desktop.core import deb_transport, xe_memory
    from castlearq_desktop.core.gguf_profile import GgufProfileStore, GgufVulkanProfile
    from castlearq_desktop.core.system_snapshot import parse_detection
    from castlearq_desktop.ui.system_pages import HardwarePage, observation
    from PySide6.QtWidgets import QLabel

    deb_transport.enable()
    qt = app.create_application([])
    old = "/usr/lib/castlearq-desktop/0.2.0+deb.1-3~ubuntu26.10.1/runtime/llama.cpp"
    bdf = "0000:03:00.0"
    profile = GgufVulkanProfile(
        old+"/llama-server",
        "94befc7795b2b13aefe1d266c7fd7957f8cf20e99f2fedd77c5d344be4e92769",
        "139111bedc364f68202bc422561aa44db9a8b446558ac7afd54958b158def27b",
        "Vulkan0", bdf, "/usr/share/vulkan/icd.d/intel_icd.json", old, True,
    )
    store = GgufProfileStore.for_desktop()
    store.save(profile)
    data = Path(os.environ["XDG_DATA_HOME"])
    sentinels = [data/"models"/"fixture", data/"history.fixture", Path(store.directory)/"preferences.fixture"]
    for path in sentinels:
        path.write_text("unchanged")
    for _ in range(2):
        runtime, _, issues = app._resolve_public_gguf_runtime(None, deb_pin=pin)
        assert not issues and runtime.general_gguf, issues
        assert runtime.vulkan[:2] == ("Vulkan0", bdf)
        assert store.load().enabled and store.load().runtime_dir == str(launch["ROOT"]/"runtime/llama.cpp")
    assert all(p.read_text()=="unchanged" for p in sentinels)
    print("R3 migration + reopen OK, Vulkan0", bdf, "sentinels preserved")
    report = parse_detection(subprocess.check_output(
        [pin["python"], "-IB", "-m", "castlearq.main", "detect", "--json"], timeout=30))
    page = HardwarePage(lambda: None)
    page.set_detection(report)
    index, = [i for i,g in enumerate(report["gpus"]) if observation(g["pci_address"]) == bdf]
    labels = [label.text() for label in page.gpus.itemAt(index).widget().findChildren(QLabel)]
    print(labels)
    assert "VRAM dedicada utilizable (Xe)" in labels
    total, used = xe_memory.snapshot(bdf)
    print("Xe bytes (separate sample)", total, "estimated used", used, "estimated free", total-used)
    assert launch["verify"]() == pin


if __name__ == "__main__":
    assert __debug__ and sys.flags.no_site and sys.flags.isolated
    with tempfile.TemporaryDirectory() as tmp:
        clean_home(tmp)
        exercise()
