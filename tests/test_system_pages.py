# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QLabel

from castlearq_desktop.core.download_service import StoreInfo
from castlearq_desktop.core.openvino_client import CoreOpenVINOClient
from castlearq_desktop.core.system_snapshot import parse_runtime
from castlearq_desktop.core.update_discovery import CoreUpdateDiscoveryState, UpdateDiscoveryResult
from castlearq_desktop.core.version_admission import SUPPORTED_CORE_VERSIONS
from castlearq_desktop.ui.main_window import MainWindow
from castlearq_desktop.ui.openvino_view import OpenVINOView
from castlearq_desktop.ui.system_pages import HardwarePage, runtime_state


def known(value):
    return {"status": "known", "value": value}


@pytest.fixture
def detection():
    return {
        "system": {"operating_system": known("Linux de prueba")},
        "cpu": {"model": known("CPU de prueba"), "architecture": known("x86_64"), "cores": known(12)},
        "memory": {"total_bytes": known(16 * 2**30)},
        "gpus": [{"name": known("GPU de prueba"), "driver": known("xe"),
                  "vram_bytes": known(4 * 2**30), "vram_available_bytes": known(2 * 2**30)}],
        "runtimes": [{"name": "llama.cpp", "available": True}],
        "backends": [{"name": "Vulkan", "available": True}],
    }


@pytest.fixture
def openvino_report():
    return {"installed": True, "available": True, "genai_available": True, "genai_installed": True,
            "version": "fixture", "device_enumeration_status": "available", "supported_devices": ["GPU"]}


def test_hardware_reports_total_and_available_memory_separately(qtbot, detection):
    page = HardwarePage(lambda: None)
    qtbot.addWidget(page)
    page.set_detection(detection)
    assert page.os.text() == "Linux de prueba"
    assert page.cpu.text() == "CPU de prueba"
    assert page.threads.text() == "12"
    assert page.ram.text() == "16,00 GiB"
    assert page.ram_available.text() == "Core no la informa"
    labels = {label.text() for label in page.gpus.itemAt(0).widget().findChildren(QLabel)}
    assert {"xe", "4,00 GiB", "2,00 GiB", "VRAM total detectada", "VRAM disponible"} <= labels


def test_partial_detection_empty_devices_and_error_are_distinct(qtbot):
    page = HardwarePage(lambda: None)
    qtbot.addWidget(page)
    assert "sin verificar" in page.gpu_notice.text()
    page.set_detection({"cpu": {}, "memory": {}, "gpus": [], "runtimes": []})
    assert page.cpu.text() == "Sin verificar"
    assert page.gpus.count() == 0
    assert "no detectó" in page.gpu_notice.text()
    page.set_detection(failed=True)
    assert "Falló" in page.notice.text()
    assert page.notice.property("tone") == "error"


@pytest.mark.parametrize(("data", "state"), [
    ({"available": True}, "Disponible"),
    ({"installed": True}, "Instalado"),
    ({"installed": True, "available": False}, "Instalado · no disponible"),
    ({"availability": "not_found"}, "No disponible"),
    ({"availability": "found_unusable"}, "Incompatible"),
    ({"availability": "probe_error"}, "Sin verificar"),
])
def test_runtime_states(data, state):
    assert runtime_state(data)[0] == state


def test_runtime_cli_negative_exit_preserves_unusable_evidence():
    document = {
        "schema": "castlearq.cli", "command": "runtime", "exit_code": 1,
        "payload": {"runtime": {"availability": "found_unusable"}, "capability": {}},
    }
    assert parse_runtime(json.dumps(document))["runtime"]["availability"] == "found_unusable"
    document["exit_code"] = 2
    with pytest.raises(ValueError):
        parse_runtime(json.dumps(document))


def test_one_refresh_updates_hardware_home_and_settings(qtbot, detection, openvino_report, monkeypatch):
    settings = SimpleNamespace(load=lambda: None)
    win = MainWindow(interpreter_settings=settings, model_hub=True, private_core_version="0.9.0")
    qtbot.addWidget(win)
    win._private_identity = {"tree": "fixture-tree"}
    settings.load = lambda: "/interprete-de-prueba"
    win._last_readiness_ready = True
    for probe in win._system_probes.values():
        monkeypatch.setattr(probe, "refresh", Mock())
    win._refresh_system()
    win._refresh_system()
    assert not win._hardware_page.refresh.isEnabled()
    for probe in win._system_probes.values():
        probe.refresh.assert_called_once_with("/interprete-de-prueba")

    win._system_probes["detect"].finished.emit(detection)
    assert win._home._hardware_values["cpu"][0].text() == win._hardware_page.cpu.text() == "CPU de prueba"
    runtime = {"runtime": {"availability": "available", "executable_path": known("/fixture/llama")},
               "capability": {"supported_backends": ["Vulkan"]},
               "devices": [{"identifier": "Vulkan0", "backend": "Vulkan", "name": "GPU de prueba",
                            "memory_total_mib": 4096, "memory_available_mib": 2048}]}
    win._system_probes["runtime"].finished.emit(runtime)
    win._system_probes["openvino"].finished.emit(openvino_report)
    assert "/fixture/llama" in win._settings_page.runtime.text()
    assert "2048 MiB disponibles" in win._hardware_page.vulkan.text()
    assert win._hardware_page.refresh.isEnabled()
    assert win._home._runtime_rows.count() == 2


class InferenceFixture(QObject):
    completed = Signal(str, str)
    failed = Signal(str)
    busy_changed = Signal(bool)
    is_busy = False

    def __init__(self):
        super().__init__()
        self.infer = Mock()


def test_registered_ir_keeps_exact_identity_on_public_accredited_flow(qtbot, openvino_report):
    service = InferenceFixture()
    view = OpenVINOView(service)
    qtbot.addWidget(view)
    view.set_runtime_report(openvino_report)
    view.set_models(["demo"], formats={"demo": "OpenVINO IR"}, artifacts=[
        {"model_id": "demo", "artifact_id": "artifact-1", "content_id": "content-1"},
    ])
    view.set_inference_supported(True)
    view._device.setCurrentText("GPU")
    view._prompt.setText("Texto del fixture")
    assert view._runtime_state.text() == "Disponible" and view._run.isEnabled()
    assert view._device.count() == 1
    assert view._device.itemText(0) == "GPU"
    view._run.click()
    assert service.infer.call_args.kwargs["device"] == "GPU"
    assert service.infer.call_args.kwargs["artifact_id"] == "artifact-1"
    assert service.infer.call_args.kwargs["content_id"] == "content-1"


def test_private_gate_blocks_even_if_runtime_and_ir_are_present(qtbot, openvino_report):
    service = InferenceFixture()
    view = OpenVINOView(service, private=True)
    qtbot.addWidget(view)
    view.set_inference_supported(True)
    view.set_runtime_report({**openvino_report, "supported_devices": ["GPU", "NPU"]})
    view.set_models(["demo"], formats={"demo": "OpenVINO IR"})
    view._prompt.setText("Texto del fixture")
    assert view._runtime_state.text() == "Disponible"
    assert view._device.count() == 0 and not view._run.isEnabled()
    view._on_run()
    service.infer.assert_not_called()
    view.set_runtime_report({**openvino_report, "available": False, "installed": False,
                             "genai_available": False, "genai_installed": False, "supported_devices": []})
    assert view._runtime_state.text() == "No disponible"
    assert "openvino_genai" in view._runtime_note.text()


def test_settings_versions_identity_and_effective_path(qtbot):
    win = MainWindow(model_hub=True, private_core_version="0.9.0")
    qtbot.addWidget(win)
    from castlearq_desktop.ui.system_pages import SettingsPage

    settings = SettingsPage(private_version="0.9.0",
                            private_identity={"tree": "private-tree", "wheel_sha256": "wheel-digest"},
                            autostart=True)
    qtbot.addWidget(settings)
    store = StoreInfo("/fixture/modelos", "config", False)
    win._set_store(store)
    assert win._hardware_page.store_path.text() == win._settings_page.store_path.text() == store.path
    assert "aún no creado" in win._settings_page.store_notice.text()
    labels = {label.text() for label in settings.findChildren(QLabel)}
    assert {"0.2.0+deb.1", "0.9.0", ", ".join(sorted(SUPPORTED_CORE_VERSIONS)), "private-tree",
            "wheel-digest", "Automático · candidato privado verificado"} <= labels
    release = UpdateDiscoveryResult(
        state=CoreUpdateDiscoveryState.NEWER_STABLE_NOT_ADMITTED,
        installed_version="0.9.0", latest_stable="0.9.1", admitted_versions=SUPPORTED_CORE_VERSIONS,
        search_failure=None, installed_failure=None, technical_context={},
    )
    win._updates_section._on_finished(release)
    assert win._settings_page.core_version.text() == "0.9.0"
    assert "0.9.1" in win._updates_section._detail.text()


@pytest.mark.parametrize(("failure", "status"), [
    (None, "incompatible_version"),
    (ConnectionRefusedError(), "connection_refused"),
    (TimeoutError(), "not_evaluated"),
])
def test_private_port_check_never_calls_http(monkeypatch, failure, status):
    import socket
    from contextlib import nullcontext

    from castlearq_desktop.core.startup_controller import MonotonicClock
    from castlearq_desktop.core.startup_coordinator import CoreStartupCoordinator

    connect = Mock(return_value=nullcontext(), side_effect=failure)
    monkeypatch.setattr(socket, "create_connection", connect)
    http = Mock()
    coordinator = CoreStartupCoordinator(
        settings=Mock(), clock=MonotonicClock(), transport=http, private_core_check=lambda: None,
    )
    result = coordinator.connect_existing()
    assert result.status.value == status and result.version is None
    assert coordinator.spawn_calls == 0
    http.assert_not_called()


def test_sealed_openvino_requires_exact_ir_and_live_sdk_evidence(qtbot, openvino_report):
    service = InferenceFixture()
    view = OpenVINOView(service, private=True, private_inference=True)
    qtbot.addWidget(view)
    view.set_inference_supported(True)
    view.set_models(["demo"], formats={"demo": "OpenVINO IR"})
    assert not view._run.isEnabled()
    view.set_runtime_report({**openvino_report, "supported_devices": ["GPU", "NPU"]})
    assert view._device.count() == 1 and view._device.currentText() == "GPU"
    assert not view._run.isEnabled()
    view.set_models(
        ["demo"], formats={"demo": "OpenVINO IR"},
        artifacts=[{"model_id": "demo", "artifact_id": "artifact-1", "content_id": "content-1"}],
    )
    view._prompt.setText("Prueba")
    assert view._run.isEnabled()
    view._run.click()
    assert service.infer.call_args.kwargs["artifact_id"] == "artifact-1"
    assert service.infer.call_args.kwargs["content_id"] == "content-1"

    payload = json.dumps({
        "text": "Respuesta simulada",
        "model_id": "demo",
        "effective_device": "GPU (PCI 0000:03:00.0)",
        "runtime_metrics": {
            "source": "openvino_genai",
            "requested_device": "GPU",
            "scope": "point_inference",
            "generated_tokens": 2,
            "generation_time_seconds": 0.25,
        },
    }).encode()
    client = CoreOpenVINOClient("http://127.0.0.1", transport=lambda *args: (200, payload))
    result = client.infer("demo", "Prueba", device="GPU", artifact_id="artifact-1", content_id="content-1")
    service.last_result = result
    service.completed.emit(result.text, result.effective_device)
    assert view._output.toPlainText() == result.text
    assert view._effective_device.text() == result.effective_device
    assert "Tokens generados: 2" in view._metrics.text()

    view.set_runtime_report({**openvino_report, "genai_available": False})
    assert view._device.count() == 0 and not view._run.isEnabled()


def test_xe_display_is_pci_bound_and_distinguishes_estimates(qtbot, detection, monkeypatch):
    from castlearq_desktop.core import xe_memory
    page = HardwarePage(lambda: None)
    qtbot.addWidget(page)
    gpu = detection["gpus"][0]
    gpu["pci_address"] = known("0000:03:00.0")
    sample = Mock(return_value=(32 << 30, 2 << 30))
    monkeypatch.setattr(xe_memory, "snapshot", sample)
    page.set_detection(detection)
    sample.assert_called_once_with("0000:03:00.0")
    texts = {label.text() for label in page.gpus.itemAt(0).widget().findChildren(QLabel)}
    assert {"32,00 GiB", "2,00 GiB", "30,00 GiB", "No verificada", "No disponible",
            "En uso (estimación Xe)"} <= texts
    detection["gpus"].append(dict(gpu))
    page.set_detection(detection)
    assert sample.call_count == 1


def test_xe_region_accounting():
    import struct
    from castlearq_desktop.core.xe_memory import regions
    def region(kind, instance, total, used):
        return struct.pack("=HHIQQQQ6Q", kind, instance, 4096, total, used, *([0]*8))
    def data(*items):
        return struct.pack("=II", len(items), 0) + b"".join(items)
    ram, vram = region(0, 0, 100, 40), region(1, 1, 32, 0)
    assert regions(data(ram)) is None
    assert regions(data(vram, ram, region(1, 2, 8, 2))) == (40, 2)
    for bad in (data(vram, vram), data(vram)[:-1], data(region(1, 1, 2, 3)), b""):
        assert regions(bad) is None
