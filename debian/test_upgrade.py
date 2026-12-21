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
    old = "/usr/lib/castlearq-desktop/0.2.1~exp1-1~ubuntu26.10.1/runtime/llama.cpp"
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
    runtime, _, issues = app._resolve_public_gguf_runtime(None, deb_pin=pin)
    assert runtime is None and "Cambió el motor" in issues[0] and store.load() == profile
    print("exp1-1 rejected, old profile unchanged")
    from time import monotonic
    from time import sleep
    from castlearq_desktop.core.deb_profile import _probe
    settings = app.create_interpreter_settings()
    settings.save(pin["python"])
    window = app.MainWindow(interpreter_settings=settings, controller=None,
                            gguf_profile_store=store, gguf_profile_issues=issues)
    panel = window._gguf_panel
    panel.detect.click()
    deadline = monotonic() + 40
    while window._gguf_detecting and monotonic() < deadline:
        qt.processEvents()
        sleep(0.05)
    assert not window._gguf_detecting and store.load() == profile
    for combo, value in ((panel.device, "Vulkan0"), (panel.icd, profile.icd_path)):
        index = combo.findData(value)
        assert index >= 0, panel.issues.text()
        combo.setCurrentIndex(index)
    panel.save.click()
    saved = store.load()
    assert saved and not saved.enabled and saved.pci_bdf == bdf, panel.issues.text()
    assert saved.server_sha256 != profile.server_sha256 and saved.plugin_sha256 != profile.plugin_sha256
    assert saved.icd_path == profile.icd_path and _probe(pin["python"], saved)
    panel.activation.click()
    assert store.load() == saved.with_enabled(True)
    window.close()
    for _ in range(2):
        runtime, _, issues = app._resolve_public_gguf_runtime(None, deb_pin=pin)
        assert not issues and runtime.general_gguf, issues
        assert runtime.vulkan[:2] == ("Vulkan0", bdf)
        assert store.load().enabled and store.load().runtime_dir == str(launch["ROOT"]/"runtime/llama.cpp")
    assert all(p.read_text()=="unchanged" for p in sentinels)
    print("Explicit Qt reselection + activation + reopen OK, Vulkan0", bdf, "sentinels preserved")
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
