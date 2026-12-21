# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""The local workstation overview using inventory and detection observations."""
from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from castlearq_desktop.ui.history_time import local_history_time
from castlearq_desktop.ui.shell import card, divider, line_icon
from castlearq_desktop.ui.system_pages import gpu_memory, records, runtime_state
from castlearq_desktop.ui.styles import action_button, set_tone, text_label


def _observation(value):
    return value.get("value") if isinstance(value, dict) and value.get("status") == "known" else None


def _gib(value):
    count = _observation(value)
    return f"{count / 1024**3:.1f} GiB" if type(count) is int and count > 0 else "Sin verificar"


def _with_icon(label, glyph):
    row = QHBoxLayout()
    row.setSpacing(8)
    icon = text_label()
    icon.setPixmap(line_icon(glyph).pixmap(QSize(18, 18)))
    row.addWidget(icon)
    row.addWidget(label)
    row.addStretch()
    return row


class HomeView(QScrollArea):
    chat_requested = Signal()
    discover_requested = Signal()
    library_requested = Signal()
    runtime_requested = Signal()

    def __init__(self, start_button, *, private_core=False):
        super().__init__()
        self.setWidgetResizable(True)
        self.setAccessibleName("Inicio")
        self._private_core = private_core
        self._compact = None
        canvas = QWidget()
        canvas.setObjectName("homeCanvas")
        self.setWidget(canvas)
        layout = QVBoxLayout(canvas)
        layout.setContentsMargins(32, 27, 32, 20)
        layout.setSpacing(16)

        self._hero = QGridLayout()
        self._hero.setSpacing(16)
        self._intro = QWidget()
        lead = QVBoxLayout(self._intro)
        lead.setContentsMargins(0, 3, 0, 0)
        lead.setSpacing(9)
        lead.addWidget(text_label("ESTACIÓN LOCAL", "eyebrow"))
        lead.addWidget(text_label("Te damos la bienvenida a CastleArq", "title", wrap=True))
        lead.addWidget(text_label("Explora modelos y conversa con los artefactos admitidos en este equipo.", "muted", wrap=True))
        links = QHBoxLayout()
        new_chat = action_button("Ir a Chat", "primary")
        new_chat.setIcon(line_icon("chat"))
        new_chat.clicked.connect(self.chat_requested)
        explore = action_button("Descubrir modelos")
        explore.setIcon(line_icon("search"))
        explore.clicked.connect(self.discover_requested)
        links.addWidget(new_chat)
        links.addWidget(explore)
        links.addStretch()
        lead.addLayout(links)
        lead.addStretch()

        self._core = card()
        core = QVBoxLayout(self._core)
        core.setContentsMargins(16, 12, 16, 12)
        heading = _with_icon(text_label("Estado de Core", "value"), "activity")
        self._badge = text_label(role="badge")
        heading.addWidget(self._badge)
        core.addLayout(heading)
        self._core_title = text_label(role="section", wrap=True)
        self._core_note = text_label(role="caption", wrap=True)
        self._core_version = text_label(role="caption", wrap=True)
        core.addWidget(self._core_title)
        core.addWidget(self._core_note)
        core.addWidget(divider())
        core.addWidget(self._core_version)
        controls = QHBoxLayout()
        controls.addWidget(start_button)
        controls.addStretch()
        core.addLayout(controls)
        self.set_core("disconnected")
        layout.addLayout(self._hero)

        heading = QHBoxLayout()
        heading.addWidget(text_label("Hardware detectado", "section"))
        heading.addStretch()
        runtime_link = action_button("Ver hardware  ›", "link")
        runtime_link.clicked.connect(self.runtime_requested)
        heading.addWidget(runtime_link)
        layout.addLayout(heading)
        self._hardware = QGridLayout()
        self._hardware.setSpacing(12)
        self._hardware_cards = []
        self._hardware_values = {}
        for key, title, icon in (
            ("gpu", "GPU", "gpu"), ("vram", "VRAM", "cpu"), ("ram", "RAM", "memory"), ("cpu", "CPU", "cpu"),
        ):
            panel = card()
            panel.setMinimumHeight(110)
            panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
            fields = QVBoxLayout(panel)
            fields.setContentsMargins(14, 11, 14, 12)
            fields.addLayout(_with_icon(text_label(title, "group"), icon))
            value = text_label("Sin verificar", "value", wrap=True)
            note = text_label("Disponible al conectar Core", "caption", wrap=True)
            fields.addWidget(value)
            fields.addWidget(note)
            fields.addStretch()
            self._hardware_values[key] = (value, note)
            self._hardware_cards.append(panel)
        layout.addLayout(self._hardware)

        self._lower = QGridLayout()
        self._lower.setSpacing(16)
        self._recent = card()
        recent = QVBoxLayout(self._recent)
        recent.setContentsMargins(16, 11, 16, 14)
        bar = QHBoxLayout()
        bar.addWidget(text_label("Modelos recientes", "section"))
        bar.addStretch()
        library = action_button("Ver biblioteca  ›", "link")
        library.clicked.connect(self.library_requested)
        bar.addWidget(library)
        recent.addLayout(bar)
        recent.addWidget(divider())
        self._inventory = text_label("Conecta Core para consultar la biblioteca local.", "caption", wrap=True)
        recent.addWidget(self._inventory)
        self._recent_rows = text_label("No hay usos registrados en este perfil.", "muted", wrap=True)
        self._recent_rows.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        recent.addWidget(self._recent_rows)
        recent.addStretch()
        self._empty_action = action_button("Explorar Model Hub  ›", "link")
        self._empty_action.clicked.connect(self.discover_requested)
        self._empty_action.hide()
        recent.addWidget(self._empty_action, 0, Qt.AlignmentFlag.AlignLeft)

        self._runtimes = card()
        runtimes = QVBoxLayout(self._runtimes)
        runtimes.setContentsMargins(16, 11, 16, 14)
        bar = QHBoxLayout()
        bar.addWidget(text_label("Estado de runtimes", "section"))
        bar.addStretch()
        open_runtime = action_button("Consultar  ›", "link")
        open_runtime.clicked.connect(self.runtime_requested)
        bar.addWidget(open_runtime)
        runtimes.addLayout(bar)
        runtimes.addWidget(divider())
        self._runtime_notice = text_label("Core todavía no ha verificado los runtimes.", "muted", wrap=True)
        runtimes.addWidget(self._runtime_notice)
        self._runtime_rows = QVBoxLayout()
        runtimes.addLayout(self._runtime_rows)
        runtimes.addStretch()
        layout.addLayout(self._lower, 1)
        layout.addWidget(divider())
        layout.addWidget(text_label("La inferencia se ejecuta en este equipo.", "caption"))
        self._arrange(1050)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange(self.viewport().width())

    def _arrange(self, width):
        compact = width < 820
        if compact == self._compact:
            return
        self._compact = compact
        for section, widgets, stretch in (
            (self._hero, [self._intro, self._core], (2, 1)),
            (self._hardware, self._hardware_cards, (1, 1, 1, 1)),
            (self._lower, [self._recent, self._runtimes], (2, 1)),
        ):
            columns = (2 if section is self._hardware else 1) if compact else len(widgets)
            for item in widgets:
                section.removeWidget(item)
            for col in range(len(widgets)):
                section.setColumnStretch(col, stretch[col] if col < columns else 0)
            for index, item in enumerate(widgets):
                section.addWidget(item, index // columns, index % columns)

    def set_core(self, state, version=None, *, note=None):
        badge, title, default_note, tone = {
            "disconnected": ("Desconectado", "Core sin conexión", "Inicia el Core privado para buscar modelos y consultar la biblioteca.", "neutral"),
            "preparing": ("Preparando", "Conectando con Core", "Validando el intérprete y la disponibilidad del servidor.", "warning"),
            "connected": ("Operativo", "Core en ejecución", "El controlador ha confirmado la conexión.", "success"),
            "stopping": ("Deteniendo", "Cerrando Core", "Desktop está esperando el cierre del proceso.", "warning"),
            "error": ("Error", "Core no está disponible", "Consulta los detalles en Configuración → Avanzado.", "error"),
        }[state]
        self._badge.setText(badge)
        set_tone(self._badge, tone)
        self._core_title.setText(title)
        self._core_note.setText(note or default_note)
        if state == "connected" and version:
            kind = "Candidato privado" if self._private_core else "Core admitido"
            self._core_version.setText(f"{kind} · {version} · 127.0.0.1:8000")
        else:
            self._core_version.setText("Perfil Core privado" if self._private_core else "Core local")
        return badge, tone

    def set_inventory(self, state, count=None):
        self._inventory.setText({
            "disconnected": "Conecta Core para consultar la biblioteca local.",
            "loading": "Consultando el inventario local…",
            "empty": "La biblioteca local está vacía.",
            "available": f"Artefactos locales en el inventario: {count}",
            "error": "No se pudo consultar el inventario. Puedes reintentar en Biblioteca.",
        }[state])
        set_tone(self._inventory, "error" if state == "error" else "neutral")
        self._empty_action.setHidden(state != "empty")

    def set_recent(self, rows, ok):
        if not ok:
            self._recent_rows.setText("No se pudo consultar el historial local.")
            return
        recent = {}
        for row in rows:
            name = row.get("artifact_filename") or row.get("model_id")
            if name and row.get("message_count", 0):
                recent.setdefault(name, row.get("updated_at"))
            if len(recent) == 3:
                break
        lines = [f"{name} · {local_history_time(date)}" if date else name for name, date in recent.items()]
        self._recent_rows.setText("\n".join(lines) or "No hay usos registrados en este perfil.")

    def set_detection(self, payload=None, *, loading=False, failed=False, runtime=None, openvino=None):
        notice = ("Consultando Core…" if loading else
                  "Core no pudo informar sobre este equipo." if failed else "Core todavía no ha verificado los runtimes.")
        for value, note in self._hardware_values.values():
            value.setText("Sin verificar")
            note.setText(notice if loading or failed else "Disponible al conectar Core")
        while self._runtime_rows.count():
            self._runtime_rows.takeAt(0).widget().deleteLater()
        self._runtime_notice.setText(notice)
        if payload is None:
            return

        gpus = [gpu for gpu in payload["gpus"] if isinstance(gpu, dict)]
        gpu = gpus[0] if gpus else {}
        xe = gpu_memory(gpu, gpus)
        cores = _observation(payload["cpu"].get("cores"))
        values = {
            "gpu": (_observation(gpu.get("name")) or ("No detectada" if not gpus else "Sin verificar"),
                    f"Primera de {len(gpus)} GPU detectadas" if len(gpus) > 1 else "Detección de Core"),
            "vram": ((f"{xe[0] / 2**30:.2f} GiB", "VRAM dedicada utilizable · Xe") if xe
                     else (_gib(gpu.get("vram_bytes")), "Capacidad informada de la GPU mostrada")),
            "ram": (_gib(payload["memory"].get("total_bytes")), "Memoria total del sistema"),
            "cpu": (_observation(payload["cpu"].get("model")) or "No detectado",
                    f"Procesadores lógicos informados: {cores}" if cores else "Detección de Core"),
        }
        for key, (value, note) in self._hardware_values.items():
            value.setText(values[key][0])
            note.setText(values[key][1])
        runtimes = [item for item in records(payload, "runtimes") if isinstance(item.get("name"), str)]
        if runtime is not None:
            runtimes = [item for item in runtimes if "llama.cpp" not in item["name"]]
            runtimes.insert(0, {**runtime["runtime"], "name": "llama.cpp",
                                "supported_backends": runtime["capability"].get("supported_backends")})
        if openvino is not None:
            runtimes.append({**openvino, "name": "OpenVINO"})
        self._runtime_notice.setText("Detección de Core" if runtimes else "Core no informó runtimes.")
        for runtime in runtimes:
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 3, 0, 3)
            identity = QVBoxLayout()
            identity.setSpacing(3)
            identity.addWidget(text_label(runtime["name"], "value", wrap=True))
            backends = runtime.get("supported_backends")
            if isinstance(backends, list) and backends:
                identity.addWidget(text_label(" · ".join(
                    backend for backend in backends if isinstance(backend, str)
                ), "caption", wrap=True))
            line.addLayout(identity, 1)
            state, tone = runtime_state(runtime)
            badge = text_label(state, "badge")
            set_tone(badge, tone)
            line.addWidget(badge)
            self._runtime_rows.addWidget(row)
