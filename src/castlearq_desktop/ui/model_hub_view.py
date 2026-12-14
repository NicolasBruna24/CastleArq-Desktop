# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Model Hub views. Core owns planning, transfers, recovery and registration."""
from dataclasses import dataclass
from datetime import datetime
from functools import partial
import re

from PySide6.QtCore import Qt, QSize, QTimer, Signal
from PySide6.QtGui import QColor, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView, QGridLayout, QHeaderView, QHBoxLayout, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPlainTextEdit, QProgressBar,
    QScrollArea, QSplitter, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from castlearq_desktop.ui.inventory_components import WorkspaceMessage, table
from castlearq_desktop.ui.shell import card, divider, line_icon
from castlearq_desktop.ui.styles import (
    COLOR_STATE_ERROR, COLOR_STATE_SUCCESS, COLOR_STATE_WARNING, action_button, set_tone, text_label,
)
from castlearq_desktop.core.model_hub_client import (
    HUB, OPERATIONS, OPERATION_ID, ModelHubClient, Selection, observation,
)

_TERMINAL = {"succeeded", "reused", "cancelled", "blocked", "failed", "expired"}
_STATES = {
    "running": "En curso", "cancelling": "Cancelación solicitada",
    "succeeded": "Completada", "reused": "Artefacto local reutilizado",
    "cancelled": "Cancelada", "blocked": "Bloqueada", "failed": "Fallida",
    "expired": "Identificador caducado",
}
_PHASES = {"planning": "Planificación", "transferring": "Transferencia",
           "verifying": "Verificación", "registering": "Registro", **_STATES}
_PROGRESS_STATES = {
    "pending": "Pendiente", "not_started": "Pendiente", "running": "En curso",
    "verified": "Verificada", "complete": "Completa", "completed": "Completa",
    "registered": "Registrado", "failed": "Falló", "not_required": "No requerido",
    "in_progress": "En curso", "passed": "Correcta", "interrupted": "Interrumpida",
    "partial": "Parcial",
}
_SHARD = re.compile(r"-[0-9]{5}-of-[0-9]{5}\.gguf$", re.IGNORECASE)


@dataclass(frozen=True)
class DownloadRecord:
    selection: Selection
    quantization: str | None
    status: str
    time: str
    summary: str
    result: dict


_DOWNLOAD_TONES = {"running": "info", "cancelling": "warning", "succeeded": "success",
                   "reused": "success", "blocked": "warning", "failed": "error", "expired": "warning"}


def _text(value, fallback="Sin datos"):
    value = observation(value)
    return str(value) if value is not None and value != "" else fallback


def _bytes(value):
    value = observation(value)
    if type(value) is not int:
        return "Sin datos"
    if value < 1024:
        return f"{value} B"
    scaled = float(value)
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        scaled /= 1024
        if scaled < 1024 or unit == "TiB":
            return f"{scaled:.1f} {unit} ({value:,} B)"


def _notice(status, body):
    messages = {
        "MODEL_HUB_BUSY": "Core ya está adquiriendo otra selección.",
        "MODEL_HUB_UPSTREAM_FAILED": "Core no pudo consultar Hugging Face. Vuelve a intentarlo.",
        "MODEL_HUB_INVALID_CURSOR": "La página ya no está disponible. Reinicia la búsqueda.",
        "MODEL_HUB_UNAVAILABLE": "Model Hub no está disponible en Core en este momento.",
        "MODEL_HUB_CANCEL_TOO_LATE": "El registro ya empezó o la operación terminó. Se seguirá consultando su estado.",
        "MODEL_HUB_OPERATION_NOT_FOUND": "Core ya no reconoce el identificador. Puedes reanudar la misma selección.",
    }
    code = body.get("error_code")
    return messages.get(code) or body.get("error") or f"Error HTTP de Core ({status})."


def _variant_items(repository):
    items = []
    for split in repository.get("split_sets", []):
        parts = split["files"]
        items.append((parts[0], parts, split["size_bytes"]))
    for variant in repository.get("variants", []):
        for artifact in variant["artifacts"]:
            if not _SHARD.search(artifact["filename"]):
                items.append((artifact, [artifact], artifact.get("declared_size")))
    return items


def _selection_details(label, artifact, parts, size):
    lines = [
        f"{label}", f"Revisión   {_text(artifact.get('revision'))}",
        f"Formato   {_text(artifact.get('format'))}",
        f"Cuantización   {_text(artifact.get('quantization'))}",
        f"Tamaño declarado   {_bytes(size)}",
        f"{'Primer archivo' if len(parts) > 1 else 'Archivo'}   {artifact['filename']}",
        "", "Archivos y SHA-256 declarado",
    ]
    for part in parts:
        lines.extend((f"{part['filename']} · {_bytes(part.get('declared_size'))}",
                      f"SHA-256   {_text(part.get('declared_sha256'), 'no declarado')}"))
    if len(parts) > 1:
        lines.extend(("", "Core admite la adquisición del conjunto. La ejecución fragmentada está deshabilitada."))
    return "\n".join(lines)


def _plan_details(response):
    plan, preview = response["plan"], response["selection"]
    estimate = preview.get("compatibility_estimate", {})
    screen = {"weights_fit": "Los pesos caben en la RAM instalada",
              "weights_exceed_or_fill_ram": "Los pesos igualan o superan la RAM instalada",
              "insufficient_evidence": "Evidencia insuficiente"}
    reasons = {"insufficient_space": "Espacio insuficiente", "selection_blocked": "Selección bloqueada",
               "insufficient_evidence": "Datos insuficientes"}
    status = {"ready": "Listo para descargar", "already_downloaded": "Ya disponible en el almacén",
              "blocked": "Bloqueado", "unknown": "Indeterminado"}
    return "\n".join([
        f"Plan de Core   {_text(status.get(plan.get('status')), 'desconocido')}",
        *([f"Motivo   {reasons.get(plan['reason'], plan['reason'])}"] if plan.get("reason") else []),
        f"Espacio requerido   {_bytes(plan.get('required_disk_bytes'))}",
        f"Espacio pendiente   {_bytes(plan.get('remaining_disk_bytes'))}",
        f"Espacio disponible   {_bytes(plan.get('available_disk_bytes'))}",
        "", "Estimación de pesos en CPU · admisión de ejecución indeterminada",
        _text(screen.get(estimate.get("weights_screen"))),
        f"Arquitectura   {_text(estimate.get('architecture'))}",
        f"Pesos   {_bytes(estimate.get('weights_bytes_estimate'))} · RAM instalada   {_bytes(estimate.get('installed_ram_bytes'))}",
        "La estimación supone pesos residentes en CPU y usa el tamaño declarado.",
        "La RAM instalada puede estar ocupada. Se excluyen contexto, buffers y descarga a GPU.",
        "Arquitectura, backend y ejecución requieren evidencia local.",
    ])


class ModelHubView(QWidget):
    acquired = Signal(object)
    library_requested = Signal(object)
    discover_requested = Signal()
    curated_requested = Signal()
    downloads_requested = Signal()

    def __init__(self, parent=None, *, client=None):
        super().__init__(parent)
        self._client = client if client is not None else ModelHubClient(self)
        self._ready = False
        self._epoch = 0
        self._search_generation = 0
        self._detail_generation = 0
        self._query = ""
        self._cursor = None
        self._seen = set()
        self._repository = {}
        self._variants = []
        self._selection = None
        self._attempt = None
        self._operation = None
        self._status = None
        self._polling = False
        self._cancelling = False
        self._cancel_rejected = False
        self._planning = False
        self._starting = False
        self._confirmation = None
        self._terminal_result = {}
        self._recent_downloads: dict[str, DownloadRecord] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._tabs = QTabWidget(self)
        self._tabs.tabBar().hide()
        layout.addWidget(self._tabs)
        self._build_discovery()
        self._build_downloads()
        self._timer = QTimer(self, interval=450)
        self._timer.timeout.connect(self._poll)
        self._buttons()

    def _build_discovery(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 25, 32, 18)
        layout.setSpacing(12)
        layout.addWidget(text_label("ESTACIÓN LOCAL", "eyebrow"))
        title = QHBoxLayout()
        title.addWidget(text_label("Model Hub", "title"))
        title.addStretch()
        curated = action_button("Catálogo curado  ›", "link")
        curated.clicked.connect(self.curated_requested)
        title.addWidget(curated)
        layout.addLayout(title)
        layout.addWidget(text_label("Explora modelos en Hugging Face y elige la variante que quieres descargar.",
                                    "muted", wrap=True))
        layout.addSpacing(5)

        search = QHBoxLayout()
        self._input = QLineEdit()
        self._input.setObjectName("hubQuery")
        self._input.setAccessibleName("Buscar modelos en Hugging Face")
        self._input.setPlaceholderText("Buscar modelos en Hugging Face…")
        self._input.setMaxLength(256)
        self._input.addAction(line_icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self._search = action_button("Buscar")
        search.addWidget(self._input, 1)
        search.addWidget(self._search)
        layout.addLayout(search)
        self._connection = text_label("Inicia el Core privado desde Inicio para buscar modelos.", "caption", wrap=True)
        set_tone(self._connection, "warning")
        layout.addWidget(self._connection)
        panels = QSplitter()
        panels.setChildrenCollapsible(False)
        panels.setHandleWidth(14)
        layout.addWidget(panels, 1)

        results = card()
        result_layout = QVBoxLayout(results)
        result_layout.setContentsMargins(13, 11, 13, 12)
        heading = QHBoxLayout()
        heading.addWidget(text_label("Resultados", "section"))
        heading.addStretch()
        self._result_count = text_label(role="badge")
        set_tone(self._result_count, "info")
        self._result_count.hide()
        heading.addWidget(self._result_count)
        result_layout.addLayout(heading)
        self._search_state = text_label("Escribe un nombre para buscar.", "caption", wrap=True)
        result_layout.addWidget(self._search_state)
        self._results = QListWidget()
        self._results.setProperty("role", "results")
        self._results.setAccessibleName("Repositorios encontrados")
        self._results.setIconSize(QSize(18, 18))
        self._results.setAlternatingRowColors(False)
        result_layout.addWidget(self._results, 1)
        self._more = action_button("Cargar más resultados  ›")
        result_layout.addWidget(self._more, 0, Qt.AlignmentFlag.AlignHCenter)
        panels.addWidget(results)

        details = card()
        detail_layout = QVBoxLayout(details)
        detail_layout.setContentsMargins(15, 11, 15, 12)
        detail_layout.setSpacing(8)
        detail_layout.addWidget(text_label("MODELO SELECCIONADO", "group"))
        self._repository_name = text_label("Selecciona un repositorio", "section", wrap=True)
        self._repository_name.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._repository_meta = text_label("Las variantes aparecen al abrir un resultado.", "muted", wrap=True)
        detail_layout.addWidget(self._repository_name)
        detail_layout.addWidget(self._repository_meta)
        detail_layout.addWidget(divider())
        detail_layout.addWidget(text_label("Cuantizaciones disponibles", "section"))

        self._variant = QTableWidget(0, 3)
        self._variant.setAccessibleName("Variantes exactas del repositorio")
        self._variant.setHorizontalHeaderLabels(("Variante", "Tamaño", "Compatibilidad"))
        self._variant.verticalHeader().hide()
        self._variant.verticalHeader().setDefaultSectionSize(34)
        self._variant.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._variant.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._variant.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._variant.setShowGrid(False)
        self._variant.setMinimumHeight(90)
        self._variant.setMaximumHeight(90)
        header = self._variant.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        detail_layout.addWidget(self._variant, 3)

        integrity = QHBoxLayout()
        self._integrity_title = text_label("Integridad SHA-256 y planificación", "value", wrap=True)
        integrity.addWidget(self._integrity_title, 1)
        self._checksum = text_label(role="badge")
        self._checksum.hide()
        integrity.addWidget(self._checksum, 0)
        detail_layout.addLayout(integrity)
        self._detail = QPlainTextEdit(readOnly=True)
        self._detail.setAccessibleName("Detalles y planificación")
        self._detail.setPlaceholderText("Selecciona una variante para consultar archivos, revisión y espacio.")
        self._detail.setMinimumHeight(75)
        detail_layout.addWidget(self._detail, 4)

        actions = QHBoxLayout()
        actions.addStretch()
        self._plan_button = action_button("Consultar plan")
        self._download = action_button("Descargar variante…", "primary")
        actions.addWidget(self._plan_button)
        actions.addWidget(self._download)
        detail_layout.addLayout(actions)
        panels.addWidget(details)
        panels.setSizes((438, 670))
        panels.setStretchFactor(0, 2)
        panels.setStretchFactor(1, 3)

        layout.addWidget(divider())
        layout.addWidget(text_label("Una estimación de pesos no implica admisión de ejecución.", "caption"))
        page.setMinimumHeight(650)
        self._discovery_scroll = QScrollArea()
        self._discovery_scroll.setWidgetResizable(True)
        self._discovery_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._discovery_scroll.setWidget(page)
        self._tabs.addTab(self._discovery_scroll, "Descubrir")
        self._input.textChanged.connect(self._reset_search)
        self._input.returnPressed.connect(self._new_search)
        self._search.clicked.connect(self._new_search)
        self._more.clicked.connect(lambda: self._search_page(self._cursor))
        self._results.currentItemChanged.connect(self._inspect)
        self._variant.itemSelectionChanged.connect(lambda: self._choose(self._selected_row()))
        self._plan_button.clicked.connect(lambda: self._plan(self._selection, confirm=False))
        self._download.clicked.connect(lambda: self._plan(self._selection, confirm=True))

    def show_downloads(self, downloads):
        self._tabs.setCurrentIndex(int(downloads))

    def _build_downloads(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 25, 32, 18)
        layout.setSpacing(12)
        layout.addWidget(text_label("ESTACIÓN LOCAL", "eyebrow"))
        layout.addWidget(text_label("Descargas", "title"))
        layout.addWidget(text_label("Consulta el progreso y las operaciones observadas en esta sesión.", "muted", wrap=True))

        self._empty_downloads = WorkspaceMessage("download")
        self._empty_downloads.update("Aún no hay descargas",
                                     "Elige una variante en Model Hub para iniciar una adquisición.", browse=True)
        self._empty_downloads.button.clicked.connect(self.discover_requested)
        layout.addWidget(self._empty_downloads.panel, 1)

        self._download_card = card()
        active = QVBoxLayout(self._download_card)
        active.setContentsMargins(16, 12, 16, 12)
        active.setSpacing(8)
        header = QHBoxLayout()
        self._download_heading = text_label("ADQUISICIÓN", "group")
        header.addWidget(self._download_heading, 1)
        self._download_badge = text_label(role="badge")
        header.addWidget(self._download_badge)
        active.addLayout(header)
        self._progress_values = {
            key: text_label("—", role, wrap=True) for key, role in (
                ("model", "section"), ("quantization", "caption"), ("operation", "caption"),
                ("transferred_bytes", "value"), ("total_bytes", "value"), ("reused_bytes", "value"),
                ("current_file", "caption"), ("files", "value"), ("phase", "value"),
                ("verification", "caption"), ("registration", "caption"),
            )
        }
        self._progress_values["operation"].setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        identity = QVBoxLayout()
        identity.setSpacing(2)
        identity.addWidget(self._progress_values["model"])
        identity.addWidget(self._progress_values["quantization"])
        active.addLayout(identity)
        self._download_state = text_label(role="caption", wrap=True)
        active.addWidget(self._download_state)
        self._progress = QProgressBar()
        self._progress.setTextVisible(False)
        self._progress.setFixedHeight(11)
        self._progress.setAccessibleName("Progreso de adquisición")
        measures = QHBoxLayout()
        measures.addWidget(self._progress, 1)
        self._percent = text_label("—", "caption")
        measures.addWidget(self._percent)
        active.addLayout(measures)

        fields = QGridLayout()
        fields.setHorizontalSpacing(20)
        fields.setVerticalSpacing(3)
        for col, (key, label) in enumerate((
            ("transferred_bytes", "Bytes transferidos"), ("total_bytes", "Tamaño total"),
            ("reused_bytes", "Bytes reutilizados"), ("files", "Archivos completados"),
        )):
            fields.setColumnStretch(col, 1)
            fields.addWidget(text_label(label, "caption", wrap=True), 0, col)
            fields.addWidget(self._progress_values[key], 1, col)
        active.addLayout(fields)
        active.addWidget(divider())
        phases = QHBoxLayout()
        for key, label in (("phase", "Fase actual"), ("verification", "Verificación"), ("registration", "Registro")):
            column = QVBoxLayout()
            column.setSpacing(3)
            column.addWidget(text_label(label, "caption"))
            column.addWidget(self._progress_values[key])
            phases.addLayout(column, 1)
        active.addLayout(phases)

        current_file = QHBoxLayout()
        current_file.addWidget(text_label("Fragmento activo", "caption"))
        current_file.addWidget(self._progress_values["current_file"], 1)
        active.addLayout(current_file)
        active.addWidget(self._progress_values["operation"])
        self._cancel = action_button("Solicitar cancelación")
        self._resume = action_button("Reanudar la misma selección…", "primary")
        self._library = action_button("Abrir Biblioteca", "primary")
        controls = QHBoxLayout()
        controls.addStretch()
        for button in (self._cancel, self._resume, self._library):
            controls.addWidget(button)
        active.addLayout(controls)
        layout.addWidget(self._download_card)

        self._history_card = card()
        history = QVBoxLayout(self._history_card)
        history.setContentsMargins(16, 12, 16, 12)
        history.addWidget(text_label("Operaciones recientes de esta sesión", "section"))
        self._download_history = table(("Hora", "Modelo y cuantización", "Estado", "Resultado"),
                                       "Operaciones recientes observadas")
        heading = self._download_history.horizontalHeader()
        heading.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        heading.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        heading.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        heading.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        history.addWidget(self._download_history, 1)
        self._history_action = action_button("")
        history.addWidget(self._history_action, 0, Qt.AlignmentFlag.AlignRight)
        self._download_history.itemSelectionChanged.connect(self._sync_history_action)
        self._history_action.clicked.connect(self._use_history_record)
        layout.addWidget(self._history_card, 1)
        self._first_download_space = QWidget()
        layout.addWidget(self._first_download_space, 1)
        layout.addWidget(divider())
        layout.addWidget(text_label("El registro incorpora el modelo a Biblioteca. La ejecución requiere admisión.",
                                    "caption", wrap=True))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        page.setMinimumHeight(590)
        self._cancel.clicked.connect(self._cancel_operation)
        self._resume.clicked.connect(lambda: self._plan(self._attempt[0], confirm=True, resume=True))
        self._library.clicked.connect(lambda: self.library_requested.emit(self._terminal_result))
        self._tabs.addTab(scroll, "Descargas")

    def _render_downloads(self, active):
        has_attempt = self._attempt is not None
        self._empty_downloads.panel.setHidden(has_attempt)
        self._download_card.setVisible(has_attempt)
        self._history_card.setVisible(bool(self._recent_downloads))
        self._first_download_space.setVisible(has_attempt and not self._recent_downloads)
        self._download_heading.setText("ADQUISICIÓN ACTIVA" if active else "ÚLTIMA ADQUISICIÓN")
        text = _STATES.get(self._status, "Preparando" if self._starting else "")
        self._download_badge.setText(text)
        set_tone(self._download_badge, _DOWNLOAD_TONES.get(self._status, "neutral"))
        self._download_state.setVisible(bool(self._download_state.text()) and self._download_state.text() != text)
        self._cancel.setVisible(active)
        self._resume.setVisible(self._status in {"cancelled", "blocked", "failed", "expired"})
        self._library.setVisible(self._status in {"succeeded", "reused"})
        self._sync_history_action()

    def _remember_download(self, result, summary):
        if not self._operation or self._operation in self._recent_downloads:
            return
        selection, quantization = self._attempt
        self._recent_downloads[self._operation] = DownloadRecord(
            selection, quantization, self._status, datetime.now().strftime("%H:%M"), summary, dict(result),
        )
        if len(self._recent_downloads) > 32:
            self._recent_downloads.pop(next(iter(self._recent_downloads)))
        view = self._download_history
        existing = self._selected_history_record()
        view.clearContents()
        view.setRowCount(len(self._recent_downloads))
        for row, record in enumerate(reversed(self._recent_downloads.values())):
            model = " · ".join(filter(None, (record.selection.repository, record.quantization)))
            for col, label in enumerate((record.time, model, _STATES[record.status], record.summary)):
                item = QTableWidgetItem(label)
                item.setToolTip(label)
                item.setData(Qt.ItemDataRole.UserRole, record)
                tone = _DOWNLOAD_TONES.get(record.status)
                color = {"success": COLOR_STATE_SUCCESS, "warning": COLOR_STATE_WARNING,
                         "error": COLOR_STATE_ERROR}.get(tone)
                if col == 2 and color:
                    item.setForeground(QColor(color))
                view.setItem(row, col, item)
            if record == existing:
                view.setCurrentCell(row, 0)

    def _selected_history_record(self):
        rows = self._download_history.selectionModel().selectedRows()
        item = self._download_history.item(rows[0].row(), 0) if rows else None
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _sync_history_action(self):
        record = self._selected_history_record()
        self._history_action.setVisible(record is not None)
        if record is None:
            return
        registered = record.status in {"succeeded", "reused"}
        enabled = self._ready and (registered or self._resume_available())
        self._history_action.setText("Abrir Biblioteca" if registered else "Reanudar esta selección…")
        self._history_action.setEnabled(enabled)

    def _resume_available(self):
        return (not self._starting and not self._planning and self._confirmation is None
                and (self._operation is None or self._status in _TERMINAL))

    def _use_history_record(self):
        record = self._selected_history_record()
        if record is None or not self._history_action.isEnabled():
            return
        if record.status in {"succeeded", "reused"}:
            self.library_requested.emit(record.result)
        else:
            self._plan(record.selection, confirm=True, resume=True)

    def set_ready(self, ready):
        if self._ready == ready:
            return
        self._ready = ready
        self._connection.setVisible(not ready)
        if not ready:
            self._epoch += 1
            self._client.abort()
            self._timer.stop()
            self._polling = self._cancelling = self._planning = False
            if self._starting:
                self._status = "expired"
                self._download_state.setText("Se perdió la respuesta de Core. Puedes reanudar la selección tras reconectar.")
            self._starting = False
            if self._confirmation is not None:
                self._confirmation.reject()
            self._reset_search()
            if self._operation and self._status not in _TERMINAL:
                self._download_state.setText("Conexión interrumpida. Se consultará el identificador al reconectar.")
        elif self._operation and self._status not in _TERMINAL:
            self._timer.start()
            self._poll()
        self._buttons()

    def _request(self, method, path, callback, **kwargs):
        epoch = self._epoch

        def receive(status, body):
            if self._ready and epoch == self._epoch:
                callback(status, body)

        self._client.request(method, path, receive, **kwargs)

    def _buttons(self):
        active = self._starting or (self._operation is not None and self._status not in _TERMINAL)
        available = self._ready and not self._planning and self._confirmation is None
        self._input.setEnabled(self._ready)
        self._search.setEnabled(self._ready and bool(self._input.text().strip()))
        self._more.setEnabled(self._ready and bool(self._cursor))
        self._plan_button.setEnabled(available and self._selection is not None)
        self._download.setEnabled(available and self._selection is not None and not active)
        self._cancel.setEnabled(self._ready and self._status == "running" and not self._starting
                                and not self._cancelling and not self._cancel_rejected)
        self._resume.setEnabled(available and self._attempt is not None and not active
                                and self._status in {"cancelled", "blocked", "failed", "expired"})
        self._library.setEnabled(self._ready and self._status in {"succeeded", "reused"})
        self._render_downloads(active)

    def _reset_search(self):
        self._search_generation += 1
        self._query = ""
        self._cursor = None
        self._seen.clear()
        self._results.clear()
        self._inspect(None)
        self._search_state.setText("Escribe un nombre para buscar.")
        set_tone(self._search_state, "neutral")
        self._result_count.hide()
        self._buttons()

    def _new_search(self):
        query = self._input.text().strip()
        if self._ready and query:
            self._reset_search()
            self._query = query
            self._search_page(None)

    def _search_page(self, cursor):
        self._cursor = None
        self._buttons()
        self._search_state.setText("Buscando modelos…" if cursor is None else "Cargando más resultados…")
        set_tone(self._search_state, "info")
        query = {"query": self._query, "limit": 20}
        if cursor:
            query["cursor"] = cursor
        self._request("GET", HUB + "/search", partial(self._search_done, self._search_generation, cursor), query=query)

    def _search_done(self, generation, cursor, status, body):
        if generation != self._search_generation:
            return
        if status == 200 and isinstance(body.get("candidates"), list):
            for candidate in body["candidates"]:
                repository = candidate["repository"]
                if repository not in self._seen:
                    owner, name = repository.split("/", 1) if "/" in repository else ("", repository)
                    title = candidate.get("display_name") or name
                    author = candidate.get("author") or owner
                    item = QListWidgetItem(line_icon("cube"), f"{title}\n{author}" if author else title)
                    item.setToolTip(repository)
                    item.setData(Qt.ItemDataRole.UserRole, repository)
                    self._results.addItem(item)
                    self._seen.add(repository)
            next_cursor = body.get("next_cursor")
            self._cursor = next_cursor if isinstance(next_cursor, str) and next_cursor != cursor else None
            count = len(self._seen)
            self._result_count.setText(f"{count} modelo" if count == 1 else f"{count} modelos")
            self._result_count.setVisible(count > 0)
            self._search_state.setText("" if count else "No se encontraron modelos. Prueba con otro nombre.")
            set_tone(self._search_state, "neutral")
        else:
            self._cursor = cursor
            self._search_state.setText(_notice(status, body))
            set_tone(self._search_state, "error")
        self._buttons()

    def _inspect(self, item, *_):
        self._repository = {}
        self._variants = []
        self._variant.setRowCount(0)
        self._variant.setMaximumHeight(90)
        self._repository_name.setText("Selecciona un repositorio")
        self._repository_meta.setText("Las variantes aparecen al abrir un resultado.")
        self._choose(-1)
        if item is None or not self._ready:
            return
        repository = item.data(Qt.ItemDataRole.UserRole)
        self._repository_name.setText(repository)
        self._repository_meta.setText("Consultando repositorio…")
        self._request("GET", HUB + "/repository",
                      partial(self._inspect_done, self._detail_generation), query={"repository": repository})

    def _inspect_done(self, generation, status, body):
        if generation != self._detail_generation:
            return
        if status != 200:
            self._repository_meta.setText("Consulta de repositorio fallida.")
            self._detail.setPlainText(_notice(status, body))
            return
        self._repository = body
        self._variants = _variant_items(body)
        metadata = body.get("metadata") or {}
        self._repository_name.setText(metadata.get("display_name") or body["repository"])
        self._repository_name.setToolTip(body["repository"])
        author = _text(metadata.get("author"), "Autor desconocido")
        license_name = _text(metadata.get("license"), "Licencia desconocida")
        self._repository_meta.setText(f"{author} · {license_name} · GGUF")
        self._variant.setRowCount(len(self._variants))
        visible_rows = min(len(self._variants), 5)
        self._variant.setMaximumHeight(max(90, 35 + 34 * visible_rows))
        for row, (artifact, parts, size) in enumerate(self._variants):
            name = _text(artifact.get("quantization"), "Sin cuantización declarada")
            if len(parts) > 1:
                name += f" · {len(parts)} fragmentos"
            for col, value in enumerate((name, _bytes(size).split(" (")[0], "Sin evaluar")):
                item = QTableWidgetItem(value)
                if col == 0:
                    item.setToolTip(artifact["filename"])
                self._variant.setItem(row, col, item)
        self._variant.setCurrentCell(-1, -1)
        self._choose(-1)

    def _selected_row(self):
        indexes = self._variant.selectionModel().selectedRows()
        return indexes[0].row() if indexes else -1

    def _choose(self, row):
        self._detail_generation += 1
        self._selection = None
        self._checksum.hide()
        repository = self._repository
        if not repository:
            self._detail.clear()
        elif 0 <= row < len(self._variants):
            artifact, parts, size = self._variants[row]
            self._selection = Selection.parse(artifact)
            detail = _selection_details(repository["repository"], artifact, parts, size)
            if self._selection is None:
                detail += "\n\nCore no devolvió una revisión inmutable utilizable."
            self._detail.setPlainText(detail)
            declared = all(observation(part.get("declared_sha256")) for part in parts)
            self._checksum.setText("Declarado · por verificar" if declared else "Declaración incompleta" if len(parts) > 1 else "Sin SHA-256 declarado")
            set_tone(self._checksum, "info" if declared else "neutral")
            self._checksum.show()
        elif self._variants:
            self._detail.clear()
        else:
            self._detail.setPlainText("No hay variantes GGUF seleccionables.")
        self._buttons()

    def _plan(self, selection, *, confirm, resume=False):
        if not self._ready or selection is None or self._planning:
            return
        self._planning = True
        generation = self._detail_generation
        if resume:
            self._download_state.setText("Consultando el plan de recuperación…")
        else:
            self._detail.appendPlainText("\nConsultando el plan de Core…")
        self._buttons()
        self._request("POST", HUB + "/plan",
                      partial(self._plan_done, generation, selection, confirm, resume), payload=selection.payload())

    def _plan_done(self, generation, selection, confirm, resume, status, body):
        self._planning = False
        self._buttons()
        if not resume and generation != self._detail_generation:
            return
        preview = body.get("selection") or {}
        plan = body.get("plan")
        if status == 200 and isinstance(plan, dict) and Selection.parse(preview) == selection:
            details = _plan_details(body)
        else:
            details = _notice(status, body) if status != 200 else "La planificación no corresponde a la variante elegida."
            plan = {}
        if resume:
            self._download_state.setText(details)
        else:
            row = self._selected_row()
            self._choose(row)
            self._detail.appendPlainText("\n" + details)
            self._detail.moveCursor(QTextCursor.MoveOperation.End)
            preview_estimate = preview.get("compatibility_estimate", {})
            if plan and preview_estimate.get("weights_screen") in {"weights_fit", "weights_exceed_or_fill_ram"}:
                self._variant.item(row, 2).setText("Estimación CPU")
        if not confirm or plan.get("status") not in {"ready", "already_downloaded"}:
            return

        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setWindowTitle("Confirmar adquisición")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(f"{selection.repository}\n{selection.filename}\n{selection.revision}")
        dialog.setInformativeText(details)
        dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        dialog.button(QMessageBox.StandardButton.Yes).setText("Confirmar")
        dialog.button(QMessageBox.StandardButton.No).setText("Volver")
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        self._confirmation = dialog
        self._buttons()
        dialog.finished.connect(partial(self._confirmed, selection, observation(preview.get("quantization"))))
        dialog.open()

    def _confirmed(self, selection, quantization, result):
        dialog, self._confirmation = self._confirmation, None
        dialog.deleteLater()
        if self._ready and result == QMessageBox.StandardButton.Yes:
            self._attempt = (selection, quantization)
            self._operation = None
            self._terminal_result = {}
            self._starting = True
            self._status = None
            self._cancel_rejected = False
            self.show_downloads(True)
            self.downloads_requested.emit()
            self._download_state.setText("Solicitando adquisición a Core…")
            self._show_progress({})
            self._request("POST", OPERATIONS, self._started, payload=selection.payload())
        self._buttons()

    def _started(self, status, body):
        self._starting = False
        operation_id = body.get("operation_id")
        if status == 202 and isinstance(operation_id, str) and OPERATION_ID.fullmatch(operation_id):
            self._operation = operation_id
            self._show_operation(body)
            if self._status not in _TERMINAL:
                self._timer.start()
                self._poll()
        else:
            self._status = "failed"
            self._download_state.setText(_notice(status, body))
        self._buttons()

    def _poll(self):
        if not self._ready or not self._operation or self._polling or self._cancelling:
            return
        self._polling = True
        self._request("GET", f"{OPERATIONS}/{self._operation}", partial(self._poll_done, self._operation))

    def _poll_done(self, operation, status, body):
        self._polling = False
        if operation != self._operation:
            return
        if not self._cancelling and self._status not in _TERMINAL:
            self._operation_response(status, body)

    def _cancel_operation(self):
        if not self._cancel.isEnabled():
            return
        self._cancelling = True
        self._download_state.setText("Enviando solicitud de cancelación…")
        self._buttons()
        self._request("POST", f"{OPERATIONS}/{self._operation}/cancel", self._cancel_done)

    def _cancel_done(self, status, body):
        self._cancelling = False
        if status == 409 and body.get("error_code") == "MODEL_HUB_CANCEL_TOO_LATE":
            self._cancel_rejected = True
        self._operation_response(status, body)

    def _operation_response(self, status, body):
        if status in {200, 202} and body.get("operation_id") == self._operation:
            self._show_operation(body)
        elif status == 404 and body.get("error_code") == "MODEL_HUB_OPERATION_NOT_FOUND":
            self._status = "expired"
            self._timer.stop()
            summary = _notice(status, body)
            self._download_state.setText(f"{_STATES['expired']} · {summary}")
            self._remember_download({}, summary)
        else:
            self._download_state.setText(_notice(status, body))
        self._buttons()

    def _show_operation(self, body):
        self._status = body.get("status")
        result = body.get("result") or {}
        caption = _STATES.get(self._status, "Estado desconocido")
        if self._status in {"blocked", "failed"}:
            caption += f" · {_notice(200, result)}"
        elif self._cancel_rejected and self._status not in _TERMINAL:
            caption += " · Cancelación rechazada durante el registro."
        self._download_state.setText(caption)
        self._show_progress(body.get("progress") or {})
        if self._status in _TERMINAL:
            self._timer.stop()
            self._terminal_result = result
            if self._status in {"succeeded", "reused"}:
                self._remember_download(result, "Artefacto registrado en Biblioteca")
                self.acquired.emit(result)
            else:
                self._remember_download(result, _notice(200, result) if self._status != "cancelled"
                                        else "Cancelación confirmada por Core")

    def _show_progress(self, progress):
        selection, quantization = self._attempt
        percent = progress.get("percent")
        if isinstance(percent, (float, int)) and 0 <= percent <= 100:
            self._progress.setRange(0, 100)
            self._progress.setValue(int(percent))
            self._percent.setText(f"{int(percent)} %")
        elif self._status in _TERMINAL:
            self._progress.setRange(0, 100)
            self._progress.setValue(0)
            self._percent.setText("—")
        else:
            self._progress.setRange(0, 0)
            self._percent.setText("Sin porcentaje")
        values = {"model": selection.repository, "quantization": quantization, "operation": f"Operación · {self._operation}" if self._operation else None,
                  "phase": _PHASES.get(progress.get("phase")), "current_file": progress.get("current_file"),
                  "files": f"{_text(progress.get('completed_files'), '—')} / {_text(progress.get('total_files'), '—')}"}
        for key in ("verification", "registration"):
            values[key] = _PROGRESS_STATES.get(progress.get(key), progress.get(key))
        for key in ("transferred_bytes", "reused_bytes", "total_bytes"):
            values[key] = _bytes(progress.get(key))
        for key, value in values.items():
            self._progress_values[key].setText(_text(value, "—"))
