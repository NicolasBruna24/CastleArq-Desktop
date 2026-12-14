# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Focused UI tests for the public GGUF/Vulkan profile route.

Probes are simulated with synthetic payloads and temporary files: no Core
process is launched, no model is loaded, and no fixture is presented as
physical inference evidence.
"""

from __future__ import annotations

import json
import os
import stat
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from castlearq_desktop.core import gguf_profile
from castlearq_desktop.core.gguf_profile import GgufProfileStore, GgufVulkanProfile
from castlearq_desktop.core.interpreter_settings import InterpreterSettingsStore
from castlearq_desktop.ui.main_window import MainWindow


class _FakeSettings:
    def __init__(self):
        self.data = {}

    def value(self, key, default=None, **kwargs):
        return self.data.get(key, default)

    def setValue(self, key, value):
        self.data[key] = value

    def remove(self, key):
        self.data.pop(key, None)

    def sync(self):
        pass


@pytest.fixture()
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _make_runtime(tmp_path):
    runtime_dir = tmp_path / "llama-b10666"
    runtime_dir.mkdir(exist_ok=True)
    server = runtime_dir / "llama-server"
    server.write_bytes(b"server-sintetico")
    server.chmod(server.stat().st_mode | stat.S_IXUSR)
    plugin = runtime_dir / "libggml-vulkan.so"
    plugin.write_bytes(b"plugin-sintetico")
    icd_dir = tmp_path / "icd"
    icd_dir.mkdir(exist_ok=True)
    icd = icd_dir / "radeon.json"
    icd.write_text(json.dumps({"ICD": {"api_version": "1.0.3"}}))
    return runtime_dir, str(icd)


def _device(identifier="Vulkan0", name="GPU sintética", pci_bdf="0000:03:00.0",
            memory=8192):
    identity = None
    if pci_bdf is not None:
        identity = {
            "pci_bdf": pci_bdf,
            "vendor_id": "0x1002",
            "device_id": "0x73bf",
            "status": "verified",
            "source": "llama-runtime",
        }
    return {
        "identifier": identifier,
        "backend": "Vulkan",
        "name": name,
        "physical_identity": identity,
        "memory_total_mib": memory,
    }


def _runtime_payload(server_path, *, devices=(), availability="available"):
    executable = (
        {"status": "known", "value": str(server_path.parent / "llama")}
        if server_path is not None else {"status": "unknown"}
    )
    return {
        "runtime": {
            "canonical_id": "llama-b10666",
            "executable_name": {"status": "known", "value": "llama"},
            "executable_path": executable,
            "version": {"status": "known", "value": "b10666"},
            "availability": availability,
            "reason": None,
        },
        "capability": {"name": "llama.cpp"},
        "devices": list(devices),
        "device_enumeration_status": "available" if devices else "no_devices",
    }


def _detect_payload(pci_addresses=()):
    return {
        "cpu": {"model": "sintética", "architecture": "x86_64", "cores": 8},
        "memory": {"total_bytes": 1},
        "gpus": [
            {
                "name": f"GPU {index}",
                "pci_address": (
                    {"status": "known", "value": address}
                    if address else {"status": "unknown"}
                ),
            }
            for index, address in enumerate(pci_addresses)
        ],
        "runtimes": [],
    }


def _window(app, store, controller=None):
    settings = InterpreterSettingsStore(_FakeSettings())
    return MainWindow(
        interpreter_settings=settings, controller=controller,
        gguf_profile_store=store,
    )


def _stub_probes(window, runtime_payload, detect_payload, icd_path):
    """Make both probes finish synchronously with synthetic payloads."""
    window._gguf_probe_interpreter = lambda: "/bin/true"
    window._gguf_runtime_probe.refresh = (
        lambda interpreter: window._gguf_runtime_probe.finished.emit(runtime_payload)
    )
    window._gguf_detect_probe.refresh = (
        lambda interpreter: window._gguf_detect_probe.finished.emit(detect_payload)
    )
    return icd_path


@pytest.fixture()
def icd_dirs(monkeypatch, tmp_path):
    """Neutralize real system ICD enumeration for the window handlers."""
    def fake_icds(dirs=()):
        directory = tmp_path / "icd"
        try:
            entries = sorted(os.listdir(directory))
        except OSError:
            return ()
        return tuple(
            str(directory / name) for name in entries if name.endswith(".json")
        )
    monkeypatch.setattr(gguf_profile, "discover_system_icds", fake_icds)
    return tmp_path / "icd"


# 1. Fresh install without a configured profile.

def test_fresh_install_without_profile(app, tmp_path, icd_dirs):
    store = GgufProfileStore(str(tmp_path / "cfg"))
    window = _window(app, store)
    try:
        panel = window._gguf_panel
        assert panel is not None
        assert panel.status.text() == "Sin configurar"
        assert panel.save.isEnabled() is False
        assert panel.activation.isEnabled() is False
        assert panel.issues.text() == ""
    finally:
        window.close()


# 2. Valid runtime detection enables the save step.

def test_detection_of_valid_runtime_enables_save(app, tmp_path, icd_dirs):
    runtime_dir, icd = _make_runtime(tmp_path)
    store = GgufProfileStore(str(tmp_path / "cfg"))
    window = _window(app, store)
    try:
        _stub_probes(
            window,
            _runtime_payload(runtime_dir / "llama-server", devices=[_device()]),
            _detect_payload(("0000:03:00.0",)),
            icd,
        )
        window._on_gguf_profile_detect()
        discovery = window._gguf_discovery
        assert discovery is not None and discovery.available
        panel = window._gguf_panel
        assert panel.device.count() == 2  # placeholder + one device
        assert panel.icd.count() == 2  # placeholder + one manifest
        assert panel.save.isEnabled() is True
        assert "0000:03:00.0" in panel.pci.text()
        assert "reportada por el runtime" in panel.pci.text()
    finally:
        window.close()


# 3. Runtime absent: safe rejection, panel keeps reporting.

def test_detection_without_runtime_reports_issue(app, tmp_path, icd_dirs):
    store = GgufProfileStore(str(tmp_path / "cfg"))
    window = _window(app, store)
    try:
        _stub_probes(
            window,
            _runtime_payload(None, availability="not_found"),
            _detect_payload(()),
            None,
        )
        window._on_gguf_profile_detect()
        panel = window._gguf_panel
        assert "no resolvió un ejecutable" in panel.issues.text()
        assert panel.save.isEnabled() is False
    finally:
        window.close()


# 4. Explicit device selection when several devices exist.

def test_explicit_device_selection_is_required(app, tmp_path, icd_dirs):
    runtime_dir, icd = _make_runtime(tmp_path)
    store = GgufProfileStore(str(tmp_path / "cfg"))
    window = _window(app, store)
    try:
        _stub_probes(
            window,
            _runtime_payload(
                runtime_dir / "llama-server",
                devices=[
                    _device("Vulkan0", pci_bdf="0000:03:00.0"),
                    _device("Vulkan1", pci_bdf="0000:04:00.0"),
                ],
            ),
            _detect_payload(("0000:03:00.0", "0000:04:00.0")),
            icd,
        )
        window._on_gguf_profile_detect()
        panel = window._gguf_panel
        assert panel.device.count() == 3
        # Without an explicit selection the save is refused.
        window._on_gguf_profile_save()
        assert store.load() is None
        assert "Selecciona un dispositivo" in panel.issues.text()
        panel.device.setCurrentIndex(2)  # Vulkan1
        panel.icd.setCurrentIndex(1)
        window._on_gguf_profile_save()
        profile = store.load()
        assert profile is not None
        assert profile.device == "Vulkan1"
        assert profile.pci_bdf == "0000:04:00.0"
        assert panel.status.text() == "Configurado · inactivo"
    finally:
        window.close()


# 5. Persistence across reopen.

def test_configuration_persists_across_reopen(app, tmp_path, icd_dirs):
    runtime_dir, icd = _make_runtime(tmp_path)
    directory = str(tmp_path / "cfg")
    window = _window(app, GgufProfileStore(directory))
    try:
        _stub_probes(
            window,
            _runtime_payload(runtime_dir / "llama-server", devices=[_device()]),
            _detect_payload(("0000:03:00.0",)),
            icd,
        )
        window._on_gguf_profile_detect()
        panel = window._gguf_panel
        panel.device.setCurrentIndex(1)
        panel.icd.setCurrentIndex(1)
        window._on_gguf_profile_save()
        assert store_profile(window).enabled is False
    finally:
        window.close()
    reopened = _window(app, GgufProfileStore(directory))
    try:
        assert reopened._gguf_panel.status.text() == "Configurado · inactivo"
        assert reopened._gguf_panel.activation.isEnabled() is True
    finally:
        reopened.close()


def store_profile(window):
    return window._gguf_profile_store.load()


# 6. Ambiguous PCI identity: reported, never guessed.

def test_ambiguous_pci_blocks_profile_creation(app, tmp_path, icd_dirs):
    runtime_dir, icd = _make_runtime(tmp_path)
    store = GgufProfileStore(str(tmp_path / "cfg"))
    window = _window(app, store)
    try:
        _stub_probes(
            window,
            _runtime_payload(
                runtime_dir / "llama-server",
                devices=[_device("Vulkan0", pci_bdf=None),
                         _device("Vulkan1", pci_bdf=None)],
            ),
            _detect_payload(("0000:03:00.0", "0000:04:00.0")),
            icd,
        )
        window._on_gguf_profile_detect()
        panel = window._gguf_panel
        assert "inequívoca" in panel.issues.text()
        panel.device.setCurrentIndex(1)
        panel.icd.setCurrentIndex(1)
        window._on_gguf_profile_save()
        assert store.load() is None
        assert "identidad PCI" in panel.issues.text()
    finally:
        window.close()


def test_single_gpu_correlation_is_labeled_system(app, tmp_path, icd_dirs):
    runtime_dir, icd = _make_runtime(tmp_path)
    store = GgufProfileStore(str(tmp_path / "cfg"))
    window = _window(app, store)
    try:
        _stub_probes(
            window,
            _runtime_payload(runtime_dir / "llama-server",
                             devices=[_device(pci_bdf=None)]),
            _detect_payload(("0000:03:00.0",)),
            icd,
        )
        window._on_gguf_profile_detect()
        panel = window._gguf_panel
        assert "asociada por detección del sistema" in panel.pci.text()
    finally:
        window.close()


# 7. Altered executable or plugin: rejected, not re-hashed automatically.

def _configured_window(app, tmp_path, icd_dirs, *, enabled=False):
    runtime_dir, icd = _make_runtime(tmp_path)
    directory = str(tmp_path / "cfg")
    store = GgufProfileStore(directory)
    window = _window(app, store)
    _stub_probes(
        window,
        _runtime_payload(runtime_dir / "llama-server", devices=[_device()]),
        _detect_payload(("0000:03:00.0",)),
        icd,
    )
    window._on_gguf_profile_detect()
    panel = window._gguf_panel
    panel.device.setCurrentIndex(1)
    panel.icd.setCurrentIndex(1)
    window._on_gguf_profile_save()
    if enabled:
        window._on_gguf_profile_activation(True)
    return window, runtime_dir, store


def test_altered_executable_invalidates_saved_profile(app, tmp_path, icd_dirs):
    window, runtime_dir, store = _configured_window(app, tmp_path, icd_dirs)
    try:
        (runtime_dir / "llama-server").write_bytes(b"contenido alterado")
        window._refresh_gguf_profile_state()
        panel = window._gguf_panel
        assert panel.status.text() == "Configuración inválida · chat Vulkan no activado"
        assert "cambió respecto del registro" in panel.issues.text()
        assert "No se acepta la nueva identidad automáticamente" in panel.issues.text()
        assert store.load().enabled is False
    finally:
        window.close()


def test_altered_plugin_invalidates_saved_profile(app, tmp_path, icd_dirs):
    window, runtime_dir, store = _configured_window(app, tmp_path, icd_dirs)
    try:
        (runtime_dir / "libggml-vulkan.so").write_bytes(b"plugin alterado")
        window._refresh_gguf_profile_state()
        panel = window._gguf_panel
        assert panel.status.text() == "Configuración inválida · chat Vulkan no activado"
        assert "libggml-vulkan.so cambió" in panel.issues.text()
    finally:
        window.close()


# 8. Missing ICD manifest.

def test_removed_icd_invalidates_saved_profile(app, tmp_path, icd_dirs):
    window, runtime_dir, store = _configured_window(app, tmp_path, icd_dirs)
    try:
        profile = store.load()
        os.unlink(profile.icd_path)
        window._refresh_gguf_profile_state()
        panel = window._gguf_panel
        assert panel.status.text() == "Configuración inválida · chat Vulkan no activado"
        assert "manifiesto ICD" in panel.issues.text()
    finally:
        window.close()


# 9/10. Activation builds the observed server and enables the general profile.

class _FakeSignal:
    """Minimal stand-in for a Qt signal; only ``connect`` is exercised."""

    def __init__(self):
        self._handlers = []

    def connect(self, handler):
        self._handlers.append(handler)


class _FakeController:
    def __init__(self, state="not_started", manager=None):
        self.coordinator = SimpleNamespace(observed_runtime=None, manager=manager)
        self.lifecycle_state = SimpleNamespace(value=state)
        self.shutdown_complete = False
        self.state_changed = _FakeSignal()
        self.readiness_result = _FakeSignal()
        self.readiness_error = _FakeSignal()
        self.shutdown_requests = 0

    def request_shutdown(self):
        self.shutdown_requests += 1


def test_activation_updates_coordinator_when_core_stopped(app, tmp_path, icd_dirs):
    controller = _FakeController()
    runtime_dir, icd = _make_runtime(tmp_path)
    directory = str(tmp_path / "cfg")
    window = _window(app, GgufProfileStore(directory), controller=controller)
    try:
        _stub_probes(
            window,
            _runtime_payload(runtime_dir / "llama-server", devices=[_device()]),
            _detect_payload(("0000:03:00.0",)),
            icd,
        )
        window._on_gguf_profile_detect()
        panel = window._gguf_panel
        panel.device.setCurrentIndex(1)
        panel.icd.setCurrentIndex(1)
        window._on_gguf_profile_save()
        window._on_gguf_profile_activation(True)
        server = controller.coordinator.observed_runtime
        assert server is not None
        assert server.general_gguf is True
        assert server.streaming is False
        assert server.content_id is None
        assert server.vulkan[0] == "Vulkan0"
        assert window._general_gguf_profile is True
        chat_view = getattr(window, "_chat_view", None)
        if chat_view is not None and hasattr(chat_view, "_general_gguf_profile"):
            assert chat_view._general_gguf_profile is True
        assert panel.status.text() == "Chat GGUF activado · perfil general Vulkan"
        assert store_profile(window).enabled is True
        # Deactivation clears the runtime again.
        window._on_gguf_profile_activation(False)
        assert controller.coordinator.observed_runtime is None
        assert window._general_gguf_profile is False
        assert panel.status.text() == "Configurado · inactivo"
    finally:
        window.close()


# 11. Core running: no silent interruption, restart communicated.

def test_activation_with_core_running_defers_to_restart(app, tmp_path, icd_dirs):
    sentinel = object()
    manager = SimpleNamespace(observed_runtime=sentinel)
    controller = _FakeController(state="running", manager=manager)
    runtime_dir, icd = _make_runtime(tmp_path)
    directory = str(tmp_path / "cfg")
    window = _window(app, GgufProfileStore(directory), controller=controller)
    try:
        _stub_probes(
            window,
            _runtime_payload(runtime_dir / "llama-server", devices=[_device()]),
            _detect_payload(("0000:03:00.0",)),
            icd,
        )
        window._on_gguf_profile_detect()
        panel = window._gguf_panel
        panel.device.setCurrentIndex(1)
        panel.icd.setCurrentIndex(1)
        window._on_gguf_profile_save()
        window._on_gguf_profile_activation(True)
        assert panel.status.text() == "Se aplicará al reiniciar Desktop"
        assert "No se interrumpió ninguna conversación" in panel.notice.text()
        # The running manager is untouched; no conversation is interrupted.
        assert manager.observed_runtime is sentinel
        assert store_profile(window).enabled is True
    finally:
        window.close()


# 12. Activation without a saved profile is refused.

def test_activation_without_saved_profile_is_refused(app, tmp_path, icd_dirs):
    store = GgufProfileStore(str(tmp_path / "cfg"))
    window = _window(app, store)
    try:
        panel = window._gguf_panel
        panel.activation.setEnabled(True)
        panel.activation.setChecked(True)
        assert "Guarda primero" in panel.issues.text()
        assert store.load() is None
        assert panel.activation.isChecked() is False
    finally:
        window.close()


# 13. Recovery after an invalid configuration.

def test_recovery_after_invalid_configuration(app, tmp_path, icd_dirs):
    window, runtime_dir, store = _configured_window(app, tmp_path, icd_dirs)
    try:
        (runtime_dir / "llama-server").write_bytes(b"alterado")
        window._refresh_gguf_profile_state()
        assert window._gguf_panel.status.text() == (
            "Configuración inválida · chat Vulkan no activado"
        )
        # The user repairs the runtime and re-verifies through the same route.
        (runtime_dir / "llama-server").write_bytes(b"server-sintetico")
        _stub_probes(
            window,
            _runtime_payload(runtime_dir / "llama-server", devices=[_device()]),
            _detect_payload(("0000:03:00.0",)),
            None,
        )
        window._on_gguf_profile_detect()
        panel = window._gguf_panel
        panel.device.setCurrentIndex(1)
        panel.icd.setCurrentIndex(1)
        window._on_gguf_profile_save()
        assert panel.status.text() == "Configurado · inactivo"
        window._on_gguf_profile_activation(True)
        assert panel.status.text() == "Chat GGUF activado · perfil general Vulkan"
    finally:
        window.close()


# 14. Controlled close with a profile configured.

def test_close_is_controlled_with_profile(app, tmp_path, icd_dirs):
    window, _, store = _configured_window(app, tmp_path, icd_dirs, enabled=True)
    window.close()
    assert store.load().enabled is True
    plain = _window(app, GgufProfileStore(str(tmp_path / "cfg2")))
    plain.close()
    mocked = _window(app, GgufProfileStore(str(tmp_path / "cfg3")),
                     controller=MagicMock())
    mocked.close()


# 15. Public route keeps no private dependencies; Biblioteca fix preserved.

def test_public_route_has_no_private_dependencies(app, tmp_path, icd_dirs, monkeypatch):
    for name in list(os.environ):
        if name.startswith("CASTLEARQ_"):
            monkeypatch.delenv(name, raising=False)
    store = GgufProfileStore(str(tmp_path / "cfg"))
    window = _window(app, store)
    try:
        # No private identity, no private Core: the panel still works.
        assert window._private_identity is None
        assert window._private_core_version is None
        assert window._gguf_panel is not None
        # The pending-refresh state of the Biblioteca fix is untouched.
        assert window._pending_artifacts_refresh is False
        assert hasattr(window, "_consume_pending_artifacts_refresh")
    finally:
        window.close()
    # The XDG convention never depends on personal development paths.
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    desktop_store = GgufProfileStore.for_desktop()
    assert desktop_store.directory == str(tmp_path / "xdg" / "castlearq-desktop")


# Probe failures are surfaced, never silently ignored.

def test_failed_probe_is_reported(app, tmp_path, icd_dirs):
    store = GgufProfileStore(str(tmp_path / "cfg"))
    window = _window(app, store)
    try:
        _stub_probes(window, None, None, None)
        window._on_gguf_profile_detect()
        panel = window._gguf_panel
        assert panel.detect.isEnabled() is True
        assert panel.issues.text() != ""
        assert panel.save.isEnabled() is False
    finally:
        window.close()
