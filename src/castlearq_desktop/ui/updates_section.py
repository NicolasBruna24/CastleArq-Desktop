# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0

"""Settings Updates section (Stage 3 UI)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

from castlearq_desktop.ui.styles import action_button, text_label

from castlearq_desktop.core.update_discovery import (
    CoreUpdateDiscoveryState as S,
)

_CHECKING_TEXT = "Consultando versiones públicas de Core…"
_IDLE_TEXT = "Última versión pública de Core sin consultar."
_ALREADY_TEXT = "Ya hay una consulta en curso."


def describe_result(result):
    """Report published metadata and the public compatibility policy."""
    latest = result.latest_stable or "Sin verificar"
    statuses = {
        S.LATEST_INSTALLED: "La versión instalada coincide con la última versión pública estable.",
        S.NEWER_STABLE_ADMITTED: "Hay una versión pública estable más reciente admitida por la política pública.",
        S.NEWER_STABLE_NOT_ADMITTED: "La versión pública estable más reciente está fuera de la política pública de compatibilidad.",
        S.INSTALLED_AHEAD: "La versión declarada en la instalación es posterior a la última versión pública estable.",
        S.INSTALLED_UNKNOWN: "No se pudo confirmar la versión declarada de Core en el intérprete seleccionado.",
        S.SEARCH_FAILED: "No se pudo completar la consulta de versiones públicas.",
    }
    return statuses.get(result.state, _IDLE_TEXT), f"Última versión pública estable de Core · {latest}"


class UpdatesSection(QWidget):
    """Updates settings section: manual check + three-version display."""

    def __init__(self, controller=None, parent=None):
        super().__init__(parent)
        self._controller = controller
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._status = text_label(_IDLE_TEXT, "muted", wrap=True)
        self._detail = text_label(role="caption", wrap=True)
        self._detail.hide()
        self._detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._button = action_button("Consultar versiones públicas")
        self._button.setEnabled(controller is not None)
        self._button.clicked.connect(self._on_check)
        layout.addWidget(self._status)
        layout.addWidget(self._detail)
        layout.addWidget(self._button, 0, Qt.AlignmentFlag.AlignLeft)
        self._checking = False
        if self._controller is not None:
            self._controller.check_started.connect(self._on_started)
            self._controller.already_running.connect(self._on_already)
            self._controller.check_finished.connect(self._on_finished)
            self._controller.check_failed.connect(self._on_failed)

    def _on_check(self):
        if self._controller is None:
            return
        self._controller.check()

    def _on_started(self):
        self._checking = True
        self._button.setEnabled(False)
        self._detail.hide()
        self._status.setText(_CHECKING_TEXT)

    def _on_already(self):
        self._status.setText(_ALREADY_TEXT + " " + _CHECKING_TEXT
                              if self._checking else _ALREADY_TEXT)

    def _on_finished(self, result):
        self._checking = False
        self._button.setEnabled(True)
        status, detail = describe_result(result)
        self._status.setText(status)
        self._detail.setText(detail)
        self._detail.show()

    def _on_failed(self, message):
        self._checking = False
        self._button.setEnabled(True)
        self._status.setText("No se pudo consultar la última versión pública de Core.")

    def close_section(self):
        if self._controller is not None:
            self._controller.invalidate()


__all__ = ["UpdatesSection", "describe_result"]
