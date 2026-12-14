# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Shared window chrome and keyboard-accessible navigation."""
from PySide6.QtCore import Qt, QRectF, QSize, Signal
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QVBoxLayout, QWidget

from castlearq_desktop.ui.styles import (
    COLOR_STATE_INFO, COLOR_TEXT_SECONDARY, SIDEBAR_WIDTH, action_button,
    brand_icon, set_tone, text_label,
)


HOME, CATALOG, LIBRARY, CHAT, RUNTIME, OPENVINO, SETTINGS, HUB, DOWNLOADS = range(9)
_GROUPS = (
    ("ESPACIO DE TRABAJO", (
        (HOME, "Inicio", "home"), (CHAT, "Chat", "chat"),
        (HUB, "Model Hub", "cube"), (LIBRARY, "Biblioteca", "library"), (DOWNLOADS, "Descargas", "download"),
    )),
    ("SISTEMA", (
        (RUNTIME, "Hardware y runtimes", "cpu"), (OPENVINO, "Intel / OpenVINO", "bolt"),
        (SETTINGS, "Configuración", "settings"),
    )),
)
_LABELS = {route: (group, label) for group, routes in _GROUPS for route, label, _icon in routes}
_ICONS = {
    "home": "M3 10l9-7 9 7v10h-6v-6H9v6H3z",
    "chat": "M21 11a9 9 0 01-9 9H4l1.4-4A9 9 0 1121 11z",
    "cube": "M12 2l9 5v10l-9 5-9-5V7l9-5zm0 10v10m-9-15l9 5 9-5",
    "library": "M3 4h4v16H3zM10 4h4v16h-4zM17 5l3-1 3 15-3 1z",
    "download": "M12 3v12m-4-4l4 4 4-4M4 16v5h16v-5",
    "cpu": "M6 6h12v12H6zM9 9h6v6H9zM9 3v3m6-3v3M9 18v3m6-3v3M3 9h3m-3 6h3m12-6h3m-3 6h3",
    "bolt": "M13 2L4 14h7l-1 8 10-12h-7z",
    "settings": "M12 8a4 4 0 100 8 4 4 0 000-8zM10 2h4l1 3 3 1 3 3-1 3 1 3-3 3-3 1-1 3h-4l-1-3-3-1-3-3 1-3-1-3 3-3 3-1z",
    "shield": "M12 3l8 3v5c0 4-3 7-8 10-5-3-8-6-8-10V6l8-3zm-3 9l2 2 4-4",
    "search": "M15 10a5 5 0 11-10 0 5 5 0 0110 0zm-1 4l5 5",
    "memory": "M2 6h20v10H2zM6 9v4m4-4v4m4-4v4m4-4v4M5 16v3m5-3v3m4-3v3m5-3v3",
    "gpu": "M3 6h18v12H3zM10 12a3 3 0 11-6 0 3 3 0 016 0zm4-2h4m-4 4h4",
    "activity": "M2 12h4l3-7 4 14 3-7h6",
    "plus": "M12 5v14M5 12h14",
}


def line_icon(name, size=18):
    icon = QIcon()
    for state, color in (
        (QIcon.State.Off, COLOR_TEXT_SECONDARY), (QIcon.State.On, COLOR_STATE_INFO),
    ):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
               f'<path d="{_ICONS[name]}" fill="none" stroke="{color}" stroke-width="1.65" '
               'stroke-linecap="round" stroke-linejoin="round"/></svg>')
        renderer = QSvgRenderer(svg.encode())
        pixmap = QPixmap(size * 2, size * 2)
        pixmap.setDevicePixelRatio(2)
        pixmap.fill(Qt.GlobalColor.transparent)
        with QPainter(pixmap) as painter:
            renderer.render(painter, QRectF(0, 0, size, size))
        icon.addPixmap(pixmap, QIcon.Mode.Normal, state)
    return icon


def card():
    panel = QFrame()
    panel.setProperty("role", "card")
    return panel


def divider():
    line = QFrame()
    line.setProperty("role", "divider")
    return line


class Sidebar(QFrame):
    """Page IDs stay independent of presentation order and grouped labels."""
    currentRowChanged = Signal(int)

    def __init__(self, *, model_hub):
        super().__init__()
        self.setObjectName("sidebar")
        self.setAccessibleName("Navegación principal")
        self.setFixedWidth(SIDEBAR_WIDTH)
        self._current = -1
        self._has_hub = model_hub
        self._buttons = QButtonGroup(self)
        self._buttons.idClicked.connect(self._navigate)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 20)
        layout.setSpacing(4)

        brand = QHBoxLayout()
        symbol = text_label()
        symbol.setPixmap(brand_icon("castlearq-logo").pixmap(QSize(50, 50)))
        symbol.setAccessibleName("Símbolo de CastleArq")
        brand.addWidget(symbol)
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(text_label("CastleArq", "brand"))
        names.addWidget(text_label("DESKTOP", "group"))
        brand.addLayout(names, 1)
        layout.addLayout(brand)
        layout.addSpacing(19)

        for group, routes in _GROUPS:
            layout.addWidget(text_label(group, "group"))
            for route, caption, glyph in routes:
                if not model_hub and route == DOWNLOADS:
                    continue
                if not model_hub and route == HUB:
                    route = CATALOG
                button = action_button(caption, "nav")
                button.setIcon(line_icon(glyph))
                button.setIconSize(QSize(17, 17))
                button.setCheckable(True)
                self._buttons.addButton(button, route)
                layout.addWidget(button)
            layout.addSpacing(17)
        layout.addStretch()

        local = card()
        local_layout = QVBoxLayout(local)
        local_layout.setContentsMargins(12, 9, 12, 9)
        local_layout.setSpacing(5)
        self.connection = text_label("Core desconectado", "caption", wrap=True)
        local_layout.addWidget(self.connection)
        local_layout.addWidget(text_label("Linux · Sesión local", "caption"))
        layout.addWidget(local)

    def _navigate(self, route):
        self.setCurrentRow(route)
        if route == HUB:
            self._buttons.button(HUB).setChecked(True)

    def currentRow(self):
        return self._current

    def setCurrentRow(self, route):
        button = self._buttons.button(HUB if route == CATALOG and self._has_hub else route)
        if button is None:
            return
        button.setChecked(True)
        if self._current != route:
            self._current = route
            self.currentRowChanged.emit(route)


class Workspace(QWidget):
    def __init__(self, sidebar, pages):
        super().__init__()
        self.setObjectName("workspace")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(sidebar)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("topbar")
        top = QHBoxLayout(bar)
        top.setContentsMargins(32, 9, 32, 9)
        bar.setMinimumHeight(60)
        self._breadcrumb = text_label(role="muted")
        top.addWidget(self._breadcrumb)
        top.addWidget(text_label("›", "caption"))
        self._page = text_label()
        top.addWidget(self._page)
        top.addStretch()
        mode = text_label("Modo local", "badge")
        mode.setToolTip("La inferencia es local. La búsqueda y las descargas pueden usar internet.")
        top.addWidget(mode)
        column.addWidget(bar)
        column.addWidget(pages, 1)
        layout.addLayout(column, 1)
        self._sidebar = sidebar

    def set_route(self, route):
        group, caption = _LABELS.get(route, ("ESPACIO DE TRABAJO", "Catálogo curado"))
        if route == CATALOG and not self._sidebar._has_hub:
            caption = "Model Hub"
        self._breadcrumb.setText(group.capitalize() if route != CATALOG else "Model Hub")
        self._page.setText(caption)

    def set_connection(self, text, tone):
        self._sidebar.connection.setText(text)
        set_tone(self._sidebar.connection, tone)
