# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Shared presentation for the Biblioteca and Descargas workspace pages."""
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QAbstractItemView, QTableWidget, QVBoxLayout

from castlearq_desktop.ui.shell import card, line_icon
from castlearq_desktop.ui.styles import action_button, set_tone, text_label


def size_text(value):
    if type(value) is not int or value < 0:
        return "Sin datos"
    if value < 1024:
        return f"{value} B"
    for power, unit in enumerate(("KiB", "MiB", "GiB", "TiB"), 1):
        amount = value / (1024 ** power)
        if amount < 1024 or power == 4:
            return f"{amount:.1f} {unit}"


def table(headers, name):
    view = QTableWidget(0, len(headers))
    view.setAccessibleName(name)
    view.setHorizontalHeaderLabels(headers)
    view.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    view.verticalHeader().hide()
    view.verticalHeader().setDefaultSectionSize(42)
    view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    view.setShowGrid(False)
    return view


class WorkspaceMessage:
    def __init__(self, icon):
        self.panel = card()
        layout = QVBoxLayout(self.panel)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)
        layout.addStretch()
        glyph = text_label(role="badge")
        glyph.setPixmap(line_icon(icon, 28).pixmap(QSize(28, 28), state=QIcon.State.On))
        set_tone(glyph, "info")
        layout.addWidget(glyph, 0, Qt.AlignmentFlag.AlignHCenter)
        self.title = text_label(role="section", wrap=True)
        self.note = text_label(role="muted", wrap=True)
        for widget in (self.title, self.note):
            widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(widget)
        self.button = action_button("Ir a Model Hub", "primary")
        self.button.setIcon(line_icon("cube"))
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch()

    def update(self, title, note, *, browse=False, tone="neutral"):
        self.title.setText(title)
        self.note.setText(note)
        set_tone(self.title, tone)
        self.button.setVisible(browse)
