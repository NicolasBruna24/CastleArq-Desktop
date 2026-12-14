"""Presentation regressions for the first visual delivery."""
import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton

from castlearq_desktop.core.system_snapshot import parse_detection
from castlearq_desktop.ui.main_window import MainWindow
from castlearq_desktop.ui.shell import CATALOG, CHAT, DOWNLOADS, HOME, HUB, SETTINGS
from castlearq_desktop.ui.styles import brand_icon


def test_private_routes_and_advanced_keyboard(qtbot):
    win = MainWindow(model_hub=True, private_core_version="0.9.0")
    qtbot.addWidget(win)
    win.resize(1024, 720)
    win.show()
    assert brand_icon().availableSizes() or not brand_icon().pixmap(48, 48).isNull()
    assert win._sidebar.currentRow() == HOME
    assert not win._interpreter_label.isVisible()
    win._sidebar.setCurrentRow(SETTINGS)
    advanced = next(button for button in win.findChildren(QPushButton) if button.text() == "Avanzado")
    advanced.setFocus()
    qtbot.keyClick(advanced, Qt.Key.Key_Space)
    assert win._interpreter_label.isVisible() and not win._interpreter_button.isEnabled()
    win._sidebar.setCurrentRow(HUB)
    assert win._model_hub._tabs.currentIndex() == 0
    curated = next(button for button in win._model_hub.findChildren(QPushButton) if "Catálogo curado" in button.text())
    qtbot.keyClick(curated, Qt.Key.Key_Space)
    assert win._sidebar.currentRow() == CATALOG
    win._sidebar.setCurrentRow(DOWNLOADS)
    assert win._model_hub._tabs.currentIndex() == 1
    win._sidebar.setCurrentRow(CHAT)
    assert win._stacked.currentWidget() is win._chat_view


def test_home_reports_absence_failure_and_real_values(qtbot):
    win = MainWindow(model_hub=True, private_core_version="0.9.0")
    qtbot.addWidget(win)
    home = win._home
    assert home._badge.text() == "Desconectado"
    assert home._hardware_values["ram"][0].text() == "Sin verificar"
    home.set_inventory("empty")
    assert "vacía" in home._inventory.text()
    assert not home._empty_action.isHidden()
    home.set_inventory("error")
    assert "No se pudo" in home._inventory.text() and home._empty_action.isHidden()
    assert "vacía" not in home._inventory.text()
    home.set_recent([{"artifact_filename": "local.gguf", "message_count": 2, "updated_at": "2026-12-12 16:00"}], True)
    assert "local.gguf" in home._recent_rows.text()

    payload = {
        "cpu": {"model": {"status": "known", "value": "CPU informada"}},
        "memory": {"total_bytes": {"status": "known", "value": 8 * 1024**3}},
        "gpus": [],
        "runtimes": [{"name": "Runtime observado", "label": "not a name", "installed": True, "available": False}],
    }
    document = {"schema": "castlearq.cli", "command": "detect", "exit_code": 0, "payload": payload}
    home.set_detection(parse_detection(json.dumps(document)))
    assert home._hardware_values["ram"][0].text() == "8.0 GiB"
    assert home._hardware_values["gpu"][0].text() == "No detectada"
    assert home._hardware_values["vram"][0].text() == "Sin verificar"
    labels = {label.text() for label in home._runtime_rows.itemAt(0).widget().findChildren(type(home._badge))}
    assert {"Runtime observado", "Instalado · no disponible"} <= labels
    assert "not a name" not in labels
    with pytest.raises(ValueError):
        parse_detection(json.dumps(dict(document, command="list")))
