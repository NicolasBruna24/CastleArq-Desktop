# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Present Core inventory, verified storage location and concrete artifact actions."""

from __future__ import annotations

from dataclasses import replace
from pathlib import PurePath
from typing import Any, Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QHeaderView, QHBoxLayout, QLineEdit, QPlainTextEdit, QScrollArea, QSplitter,
    QStackedWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from castlearq_desktop.ui.inventory_components import WorkspaceMessage, size_text, table
from castlearq_desktop.ui.shell import card, divider, line_icon
from castlearq_desktop.ui.styles import (
    COLOR_STATE_ERROR, COLOR_STATE_INFO, COLOR_STATE_SUCCESS, COLOR_STATE_WARNING,
    action_button, set_tone, text_label,
)

from castlearq_desktop.core.download_service import (
    BackendDeclaration,
    LocalArtifact,
    LocalLibraryService,
    StoreInfo,
    StoreState,
    is_chat_compatible_artifact,
    _normalize_artifact_format,
)

_IDLE_TEXT = "Sin consultar"
_CHECKING_TEXT = "Consultando la biblioteca local…"
_EMPTY_TEXT = "La biblioteca local está vacía: no hay artefactos en el almacén"
_REFRESH_TEXT = "Actualizar biblioteca"
_UNVERIFIED_TEXT = "Este artefacto no está verificado por el Core."


def store_state_text(state: Optional[StoreState]) -> str:
    """Describe Core's own store state, never upgrading it on Desktop's word."""
    if state is StoreState.VERIFIED:
        return "verificado por el Core"
    if state is StoreState.DOWNLOADED:
        return "descargado (según el Core)"
    if state is StoreState.DOWNLOADING:
        return "descargando (según el Core)"
    if state is StoreState.FAILED:
        return "fallido (según el Core)"
    if state is StoreState.NOT_DOWNLOADED:
        return "no descargado (según el Core)"
    return "estado no informado por el Core"


def store_state_lines(store: Optional[StoreInfo]) -> str:
    """Describe the store Core itself selected, or say that it is unknown."""
    if store is None or not store.path:
        return "Almacén local: no informado por el Core"
    source = f" (origen: {store.source})" if store.source else ""
    existence = " · El directorio aún no existe" if store.exists is False else ""
    return f"Almacén local: {store.path}{source}{existence}"


def artifact_lines(artifact: LocalArtifact) -> list[str]:
    """Render one artifact as the lines shown in the list.

    The logical model and the concrete executable artifact are shown apart,
    with the identity Core reported (``artifact_id`` / ``content_id``),
    ``format`` and ``backend`` so several artifacts of the same model are
    never confused.
    """
    lines = [artifact.filename + (f" · GGUF fragmentado ({len(artifact.split.filenames)} archivos)"
                                  if artifact.split else "")]
    lines.append(f"  Modelo: {artifact.model_id}")
    if artifact.artifact_id:
        lines.append(f"  Artefacto: {artifact.artifact_id}")
    if artifact.content_id:
        lines.append(f"  Contenido: {artifact.content_id}")
    if artifact.backend:
        lines.append(f"  Backend: {artifact.backend}")
    if artifact.format:
        lines.append(f"  Formato: {artifact.format}")
    lines.append(
        f"  Cuantización: {artifact.quantization or 'no observada por el Core'}"
    )
    lines.append(f"  Estado: {store_state_text(artifact.state)}")
    if artifact.gguf_chat is not None:
        lines.append(f"  Chat Vulkan pendiente de evaluación · {artifact.gguf_chat.device.identifier}")
    if artifact.size_bytes is not None:
        lines.append(f"  Tamaño: {artifact.size_bytes} bytes")
    return lines


def _find_artifact(
    artifacts: list,
    model_id: str,
    filename: str,
    quantization: Optional[str] = None,
    artifact_id: Optional[str] = None,
    content_id: Optional[str] = None,
) -> Optional[LocalArtifact]:
    """Locate one concrete artifact without ever guessing among ambiguities.

    When ``artifact_id`` or ``content_id`` is provided it is the primary
    discriminator: Core's artifact identity is authoritative and Desktop never
    substitutes ``filename`` for it. When no executable identity is provided,
    the match is by ``model_id`` + ``filename`` (+ ``quantization``). If the
    remaining candidates are still ambiguous, no artifact is returned: an
    explicit selection is required instead of silently picking the first.
    """
    use_quantization = not (artifact_id or content_id) and quantization is not None
    matches = [
        artifact for artifact in artifacts
        if artifact.model_id == model_id
        and artifact.filename == filename
        and (not artifact_id or artifact.artifact_id == artifact_id)
        and (not content_id or artifact.content_id == content_id)
        and (not use_quantization or artifact.quantization == quantization)
    ]
    return matches[0] if len(matches) == 1 else None


def _same_identity(a: LocalArtifact, b: LocalArtifact) -> bool:
    """Whether two artifacts denote the same logical library entry."""
    return (
        a.model_id == b.model_id
        and a.filename == b.filename
        and (a.quantization or None) == (b.quantization or None)
        and (a.artifact_id or None) == (b.artifact_id or None)
        and (a.content_id or None) == (b.content_id or None)
    )



class LocalLibraryView(QWidget):
    """Section that lists the artifacts installed in the local model store."""

    artifact_selected = Signal(object)  # LocalArtifact
    artifact_refreshed = Signal(object, object)  # Previous and updated selection
    artifact_unselected = Signal()
    open_chat_requested = Signal(object)  # LocalArtifact
    open_openvino_requested = Signal(object)  # LocalArtifact
    discover_requested = Signal()

    def __init__(
        self,
        service: LocalLibraryService,
        parent: Optional[QWidget] = None,
        *, http_refresh=None, import_gguf: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._http_refresh = http_refresh
        self._artifacts: list[LocalArtifact] = []
        self._selected: Optional[LocalArtifact] = None
        self._store: Optional[StoreInfo] = None
        #: One-shot request to select an artifact in the next real results
        #: (set after a finished acquisition, consumed by exactly one query).
        self._pending_selection: Optional[tuple[str, str, Optional[str]]] = None
        #: True while the list is being rebuilt: transient current-item
        #: changes produced by clear() are not real selection changes.
        self._repopulating = False
        #: Once Core's ``GET /v1/artifacts`` (full identity) has populated the
        #: view, the CLI-based library refresh must not overwrite it.
        self._http_populated = False
        #: Lazy check wired by MainWindow to ``ChatView.has_session``: asked
        #: right before applying a pending selection, because a chat session
        #: may open while the query runs. This view never owns session state.
        self._session_active_provider: Optional[Callable[[], bool]] = None

        self._inventory_state = "idle" if http_refresh is None else "offline"
        self._connected = http_refresh is None
        canvas = QWidget()
        layout = QVBoxLayout(canvas)
        layout.setContentsMargins(32, 25, 32, 18)
        layout.setSpacing(10)
        layout.addWidget(text_label("ESTACIÓN LOCAL", "eyebrow"))
        heading = QHBoxLayout()
        heading.addWidget(text_label("Biblioteca local", "title", wrap=True), 1)
        self._button = action_button(_REFRESH_TEXT)
        self._button.clicked.connect(self._on_refresh)
        heading.addWidget(self._button)
        self._import_button = None
        self._import_status = None
        if import_gguf is not None:
            self._import_button = action_button("Registrar GGUF local")
            self._import_button.clicked.connect(import_gguf)
            heading.addWidget(self._import_button)
        layout.addLayout(heading)
        layout.addWidget(text_label("Consulta los modelos registrados en el almacén de CastleArq.", "muted", wrap=True))
        self._status = text_label(_IDLE_TEXT, "value", wrap=True)
        self._store_label = text_label("Almacén local: sin consultar", "caption", wrap=True)
        self._store_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._status)
        layout.addWidget(self._store_label)
        if import_gguf is not None:
            self._import_status = text_label(role="caption", wrap=True)
            self._import_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self._import_status.hide()
            layout.addWidget(self._import_status)

        self._pages = QStackedWidget()
        self._message = WorkspaceMessage("library")
        self._message.button.clicked.connect(self.discover_requested)
        self._pages.addWidget(self._message.panel)
        layout.addWidget(self._pages, 1)

        listing = QWidget()
        listing_layout = QVBoxLayout(listing)
        listing_layout.setContentsMargins(0, 0, 0, 0)
        self._filter = QLineEdit()
        self._filter.setAccessibleName("Buscar modelos locales")
        self._filter.setPlaceholderText("Buscar modelos locales…")
        self._filter.addAction(line_icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self._filter.textChanged.connect(self._apply_filter)
        listing_layout.addWidget(self._filter)

        self._panels = QSplitter()
        self._panels.setChildrenCollapsible(False)
        self._panels.setHandleWidth(16)
        listing_layout.addWidget(self._panels, 1)
        results = card()
        rows = QVBoxLayout(results)
        rows.setContentsMargins(14, 12, 14, 12)
        rows.addWidget(text_label("Modelos instalados", "section"))
        self._list = table(("Archivo", "Formato", "Cuant.", "Tamaño", "Integridad", "Ejecución"),
                           "Artefactos del almacén local")
        header = self._list.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, self._list.columnCount()):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self._list.currentItemChanged.connect(self._on_current_changed)
        rows.addWidget(self._list, 1)
        self._filter_status = text_label(role="caption", wrap=True)
        rows.addWidget(self._filter_status)
        self._panels.addWidget(results)

        info = card()
        fields = QVBoxLayout(info)
        fields.setContentsMargins(14, 12, 14, 12)
        fields.addWidget(text_label("MODELO SELECCIONADO", "group"))
        self._detail_name = text_label("Selecciona una fila", "section", wrap=True)
        fields.addWidget(self._detail_name)
        fields.addWidget(divider())
        fields.addWidget(text_label("Procedencia e identidad", "value"))
        self._detail = QPlainTextEdit(readOnly=True)
        self._detail.setAccessibleName("Datos del artefacto seleccionado")
        self._detail.setPlaceholderText("Al seleccionar un artefacto verás sus datos y acciones.")
        fields.addWidget(self._detail, 1)

        self._open_chat_button = action_button("Abrir en Chat", "primary")
        self._open_chat_button.setIcon(line_icon("chat"))
        self._open_chat_button.clicked.connect(self._on_open_chat)
        self._open_openvino_button = action_button("Abrir en OpenVINO")
        self._open_openvino_button.clicked.connect(self._on_open_openvino)
        for button in (self._open_chat_button, self._open_openvino_button):
            fields.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        self._panels.addWidget(info)
        self._panels.setStretchFactor(0, 2)
        self._panels.setStretchFactor(1, 1)
        self._panels.setSizes((730, 350))
        self._pages.addWidget(listing)

        layout.addWidget(divider())
        layout.addWidget(text_label("La integridad y la ejecución son estados distintos. Importación local desde la CLI de Core.",
                                    "caption", wrap=True))
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setWidget(canvas)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._scroll)
        self._update_selection_actions(None)
        self._render_inventory()
        if self._http_refresh is None:
            self._service.started.connect(self._on_started)
            self._service.finished.connect(self._on_finished)
            self._service.failed.connect(self._on_failed)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = event.size().width() < 855
        orientation = Qt.Orientation.Vertical if compact else Qt.Orientation.Horizontal
        if self._panels.orientation() != orientation:
            self._panels.setOrientation(orientation)
            self._panels.setSizes((245, 260) if compact else (730, 350))
        self._scroll.widget().setMinimumHeight(760 if compact and self._artifacts else 550)

    def _apply_filter(self):
        terms = self._filter.text().casefold().split()
        visible = 0
        for row in range(self._list.rowCount()):
            artifact = self._list.item(row, 0).data(Qt.ItemDataRole.UserRole)
            text = " ".join(filter(None, (
                artifact.model_id, artifact.filename, artifact.format, artifact.quantization, artifact.repository,
            ))).casefold()
            match = all(term in text for term in terms)
            self._list.setRowHidden(row, not match)
            visible += int(match)
        if terms and not visible:
            self._filter_status.setText("No hay coincidencias. Prueba con otra búsqueda.")
        elif terms:
            self._filter_status.setText(f"{visible} de {self._list.rowCount()} artefactos")
        else:
            self._filter_status.clear()

    def clear_filter(self):
        self._filter.clear()

    def _set_detail(self, artifact):
        self._detail_name.setText(artifact.filename if artifact else "Selecciona una fila")
        self._detail.setPlainText("\n".join(self._detail_lines(artifact)) if artifact else "")

    def _render_inventory(self, error=None):
        state = self._inventory_state
        stale = bool(self._artifacts) and state != "ready"
        summary = ""
        if state == "ready":
            count = len(self._artifacts)
            summary = _EMPTY_TEXT if not count else f"{count} artefacto(s) registrado(s)"
            sizes = [a.size_bytes for a in self._artifacts if a.is_present and type(a.size_bytes) is int]
            if not count:
                summary += " · 0 B registrados"
            elif sizes:
                summary += f" · {size_text(sum(sizes))} en tamaños informados"
                if len(sizes) < count or any(a.backend == "openvino" for a in self._artifacts):
                    summary += " (cobertura parcial)"
        else:
            summary = {
                "idle": _IDLE_TEXT,
                "offline": "Core desconectado · inventario sin consultar",
                "loading": _CHECKING_TEXT,
                "error": error or "No se pudo consultar el inventario",
            }[state]
            if stale:
                summary += " · Se muestra la última consulta válida"
        self._status.setText(summary)
        set_tone(self._status, "error" if state == "error" else "neutral")
        self._pages.setCurrentIndex(1 if self._artifacts else 0)
        self._scroll.widget().setMinimumHeight(760 if self.width() < 855 and self._artifacts else 550)
        if not self._artifacts:
            title, note = {
                "idle": ("Inventario sin consultar", "Actualiza la biblioteca para consultar el almacén."),
                "offline": ("Core desconectado", "Inicia Core desde Inicio para consultar la biblioteca."),
                "loading": ("Consultando el inventario", "Esperando la respuesta de Core."),
                "error": ("Biblioteca no disponible", "Comprueba la conexión y vuelve a actualizar."),
                "ready": ("Aún no hay modelos instalados", "Puedes adquirir un modelo desde Model Hub."),
            }[state]
            self._message.update(title, note, browse=state == "ready", tone="error" if state == "error" else "neutral")
        self._button.setEnabled(self._connected and state != "loading")
        self._update_selection_actions(self._selected)

    # -- actions ------------------------------------------------------------

    def _on_refresh(self) -> None:
        """Ask Core for the real contents of the local store."""
        (self._http_refresh or self._service.refresh)()

    def set_connected(self, connected):
        self._connected = connected
        if not connected:
            self._inventory_state = "offline"
            self._store = None
            self._store_label.setText("Almacén local: sin consultar")
        elif self._inventory_state == "offline":
            self._inventory_state = "idle"
        self._render_inventory()

    def set_store(self, store):
        self._store = store if isinstance(store, StoreInfo) else None
        self._store_label.setText(store_state_lines(self._store))
        self._store_label.setToolTip(self._store_label.text())
        self._set_detail(self._selected)

    def show_http_loading(self) -> None:
        self._on_started()

    def show_http_error(self, message) -> None:
        self._inventory_state = "error"
        self._render_inventory(message)

    def _on_started(self) -> None:
        if self._http_populated and self._http_refresh is None:
            return
        self._inventory_state = "loading"
        self._render_inventory()

    def _on_finished(self, artifacts: list, store: Any = None) -> None:
        if self._http_populated:
            self.set_store(store)
            return
        self._display_artifacts(artifacts, store)

    def _display_artifacts(self, artifacts: list, store: Any) -> None:
        self._artifacts = list(artifacts)
        if store is not None or self._http_refresh is None:
            self.set_store(store)
        self._inventory_state = "ready"
        self._populate(self._artifacts)
        self._render_inventory()

    def _on_failed(self, message: str) -> None:
        if self._http_populated:
            return
        self._pending_selection = None
        self.show_http_error(message)

    def _populate(self, artifacts: list, *, apply_pending: bool = True) -> None:
        """Rebuild the list, keeping the logical selection stable.

        The previous selection (and the one-shot pending selection, if any)
        is resolved against the new results *before* touching the list, so
        the rebuild never looks like a deselection: no ``artifact_*`` signal
        is emitted while the logical selection does not change, and exactly
        one real signal is published afterwards when it does.
        """
        previous = self._selected
        pending = self._pending_selection if apply_pending else None
        if apply_pending:
            self._pending_selection = None

        target: Optional[LocalArtifact] = None
        applied_pending = False
        if pending is not None and self._session_active():
            # A conversation was opened while this query was running: its
            # artifact must never be replaced by the downloaded one. The
            # pending request was already consumed above, so it can neither
            # interrupt this session nor apply to a later, unrelated refresh.
            pending = None
        if pending is not None:
            target = _find_artifact(artifacts, *pending)
            applied_pending = target is not None
        if target is None and previous is not None:
            target = _find_artifact(
                artifacts,
                previous.model_id,
                previous.filename,
                previous.quantization,
                previous.artifact_id,
                previous.content_id,
            )

        self._repopulating = True
        try:
            self._list.clearContents()
            self._list.setRowCount(len(artifacts))
            self._list.setEnabled(bool(artifacts))
            for row, artifact in enumerate(artifacts):
                integrity = self._integrity(artifact)
                execution = self._execution(artifact)
                columns = (artifact.filename, artifact.format or "Sin datos",
                           self._quantization(artifact), size_text(artifact.size_bytes), integrity[0], execution[0])
                for col, label in enumerate(columns):
                    item = QTableWidgetItem(label)
                    item.setData(Qt.ItemDataRole.UserRole, artifact)
                    item.setToolTip(artifact.model_id if col == 0 else label)
                    if col in (4, 5):
                        color = (integrity if col == 4 else execution)[1]
                        if color:
                            item.setForeground(QColor(color))
                    self._list.setItem(row, col, item)
                if artifact is target:
                    self._list.setCurrentCell(row, 0)
                    self._list.scrollToItem(self._list.item(row, 0))
            if target is None:
                self._list.setCurrentCell(-1, -1)
            self._selected = target
            self._set_detail(target)
            self._apply_filter()
        finally:
            self._repopulating = False

        self._update_selection_actions(target)
        if target is None:
            if previous is not None:
                self.artifact_unselected.emit()
        elif applied_pending and (previous is None or not _same_identity(previous, target)):
            self.artifact_selected.emit(target)
        elif previous is not None and previous != target:
            self.artifact_refreshed.emit(previous, target)


    # -- selection ----------------------------------------------------------

    def _on_open_chat(self) -> None:
        if self._open_chat_button.isEnabled() and self._selected is not None:
            self.open_chat_requested.emit(self._selected)

    def _on_open_openvino(self) -> None:
        if not self._open_openvino_button.isEnabled() or self._selected is None:
            return
        self.open_openvino_requested.emit(self._selected)


    def _on_current_changed(
        self, current: Optional[QTableWidgetItem], _previous: Any
    ) -> None:
        if self._repopulating:
            # During a rebuild, Qt's transient current-item changes (clear()
            # moving the cursor through remaining items) are not real user
            # selection changes: _populate decides and reports the outcome.
            return
        artifact = current.data(Qt.UserRole) if current is not None else None
        if artifact is self._selected:
            return
        if not isinstance(artifact, LocalArtifact):
            self._selected = None
            self._set_detail(None)
            self._update_selection_actions(None)
            self.artifact_unselected.emit()
            return
        self._selected = artifact
        self._set_detail(artifact)
        self._update_selection_actions(artifact)
        self.artifact_selected.emit(artifact)

    def _update_selection_actions(self, artifact: Optional[LocalArtifact]) -> None:
        current = self._http_refresh is None or (self._connected and self._inventory_state == "ready")
        self._open_chat_button.setEnabled(current and artifact is not None and is_chat_compatible_artifact(artifact))
        self._open_openvino_button.setEnabled(
            current and artifact is not None and artifact.backend == "openvino"
            and artifact.execution_available is not False
        )

    @staticmethod
    def _quantization(artifact):
        if not artifact.quantization or artifact.quantization.casefold() == "unknown":
            return "Sin datos"
        return artifact.quantization

    @staticmethod
    def _integrity(artifact):
        if artifact.is_verified:
            return "Verificada", COLOR_STATE_SUCCESS
        if artifact.source_checksum == "verified":
            return "SHA-256 cotejado", COLOR_STATE_SUCCESS
        if artifact.problem or artifact.state is StoreState.FAILED:
            return "Incidencia", COLOR_STATE_ERROR
        return "Sin verificar", COLOR_STATE_WARNING

    @staticmethod
    def _execution(artifact):
        if artifact.execution_available is False:
            return "Bloqueada", COLOR_STATE_WARNING
        if artifact.execution_available is True:
            return "Anunciada", COLOR_STATE_INFO
        if is_chat_compatible_artifact(artifact):
            return "Selección en Chat", COLOR_STATE_INFO
        return "Sin confirmar", None

    def _detail_lines(self, artifact: LocalArtifact) -> list[str]:
        lines = [f"Artefacto: {artifact.filename}"]
        lines.append(f"  Modelo: {artifact.model_id}")
        if artifact.artifact_id:
            lines.append(f"  Artefacto: {artifact.artifact_id}")
        if artifact.content_id:
            lines.append(f"  Contenido: {artifact.content_id}")
        if artifact.backend:
            lines.append(f"  Backend: {artifact.backend}")
        if artifact.format:
            lines.append(f"  Formato: {artifact.format}")
        lines.append(
            f"  Cuantización: {self._quantization(artifact)}"
        )
        lines.append(f"  Estado: {store_state_text(artifact.state)}")
        if artifact.size_bytes is not None:
            lines.append(f"  Tamaño: {artifact.size_bytes} bytes")
        if artifact.gguf_chat is not None:
            lines.append(f"  Chat Vulkan pendiente de evaluación · {artifact.gguf_chat.device.identifier}")
            parts = (artifact.model_id, artifact.artifact_id, artifact.filename)
            if self._store is not None and self._store.path and all(
                part and part not in (".", "..") and PurePath(part).name == part for part in parts
            ):
                lines.append(f"  Ruta en el almacén: {PurePath(self._store.path).joinpath(*parts)}")
        if artifact.repository:
            lines.append(f"  Procedencia: {artifact.repository}")
        if artifact.revision:
            lines.append(f"  Revisión: {artifact.revision}")
        if artifact.split:
            lines.append(f"  Conjunto GGUF: {len(artifact.split.filenames)} archivos")
            lines.append(f"  Primer archivo: {artifact.split.entrypoint or artifact.filename}")
            if artifact.split.package_content_id:
                lines.append(f"  Contenido del conjunto: {artifact.split.package_content_id}")
        if artifact.execution_available is False:
            lines.append("  Ejecución no disponible según Core")
        elif artifact.execution_available is True:
            lines.append("  Core declara ejecución disponible · sujeta a admisión")
        elif is_chat_compatible_artifact(artifact):
            lines.append("  Seleccionable para Chat · sujeta a admisión de Core")
        if artifact.problem:
            lines.append(f"  Problema (Core): {artifact.problem}")
        if artifact.source_checksum == "verified":
            lines.append("  SHA-256 de origen verificado durante la adquisición")
        if not artifact.is_verified and artifact.source_checksum != "verified":
            lines.append(f"  {_UNVERIFIED_TEXT}")
        return lines

    def set_import_message(self, text: str, *, busy: bool = False) -> None:
        if self._import_status is not None:
            self._import_status.setText(text)
            self._import_status.show()
            self._import_button.setEnabled(not busy)

    # -- pending selection --------------------------------------------------

    def set_pending_selection(
        self,
        model_id: str,
        filename: str,
        quantization: Optional[str] = None,
        artifact_id: Optional[str] = None,
        content_id: Optional[str] = None,
    ) -> None:
        """Request the selection of one artifact in the next real results.

        Used after a finished acquisition. The request is applied only if
        Core's own results actually contain the artifact, it is consumed
        exactly once (a later, unrelated query never re-applies it), and it
        never upgrades the state Core reported for that artifact.

        ``artifact_id`` and ``content_id``, when known, are the authoritative
        discriminators; ``filename`` is never used as a substitute for them.
        """
        if not model_id or not filename:
            # Identity is incomplete: no selection can be requested safely.
            self._pending_selection = None
            return
        self._pending_selection = (
            model_id,
            filename,
            quantization,
            artifact_id,
            content_id,
        )

    def clear_pending_selection(self) -> None:
        """Drop any pending selection (failed acquisition / shutdown)."""
        self._pending_selection = None

    def set_http_artifacts(self, entries: Any) -> None:
        """Replace the library list with Core's ``GET /v1/artifacts`` results.

        These entries carry the full artifact identity
        (``artifact_id`` / ``content_id`` / ``format`` / ``backend``) so the
        user can select a concrete, executable artifact instead of a logical
        model. Entries Core could not identify are skipped.
        """
        converted: list[LocalArtifact] = []
        for entry in entries or []:
            model_id = getattr(entry, "model_id", None)
            filename = getattr(entry, "filename", None)
            if not model_id or not filename:
                continue
            state: Optional[StoreState] = None
            raw_state = getattr(entry, "state", None)
            if isinstance(raw_state, str):
                try:
                    state = StoreState(raw_state)
                except ValueError:
                    state = None
            backend = getattr(entry, "backend", None)
            split = getattr(entry, "split", None)
            converted.append(
                LocalArtifact(
                    model_id=model_id,
                    filename=filename,
                    artifact_id=getattr(entry, "artifact_id", None),
                    content_id=getattr(entry, "content_id", None),
                    backend=backend,
                    format=_normalize_artifact_format(getattr(entry, "format", None)),
                    quantization=getattr(entry, "quantization", None),
                    size_bytes=split.size_bytes if split else getattr(entry, "size_bytes", None),
                    split=split,
                    execution_available=getattr(entry, "execution_available", None),
                    repository=getattr(entry, "repository", None),
                    revision=getattr(entry, "revision", None),
                    source_checksum=getattr(entry, "source_checksum", None),
                    state=state,
                    problem=getattr(entry, "message", None),
                    backend_declaration=(
                        BackendDeclaration.VALID
                        if backend in ("gguf", "openvino")
                        else BackendDeclaration.MISSING
                    ),
                    format_declared_exact=getattr(entry, "format", None) == "GGUF",
                    chat_vulkan=getattr(entry, "chat_vulkan", None),
                    gguf_chat=getattr(entry, "gguf_chat", None),
                    chat_restore_supported=getattr(entry, "chat_restore_supported", False),
                    chat_context=getattr(entry, "chat_context", None),
                    openvino_chat_devices=getattr(entry, "openvino_chat_devices", ()),
                )
            )
        self._http_populated = True
        self._display_artifacts(converted, self._store)

    def invalidate_http_capabilities(self) -> None:
        """Keep inventory identities visible while withdrawing stale HTTP offers."""
        if not self._http_populated:
            return
        refreshed = [
            replace(
                artifact, chat_vulkan=None, gguf_chat=None, chat_restore_supported=False,
                chat_context=None, openvino_chat_devices=(),
            )
            for artifact in self._artifacts
        ]
        if refreshed != self._artifacts:
            self._artifacts = refreshed
            self._populate(refreshed, apply_pending=False)

    def set_session_active_provider(
        self, provider: Optional[Callable[[], bool]]
    ) -> None:
        """Register the lazy session check used before applying a pending selection.

        Wired by MainWindow to ``ChatView.has_session`` so the check reads the
        single source of truth at consumption time without this view importing
        the chat module or duplicating any session state.
        """
        self._session_active_provider = provider

    def _session_active(self) -> bool:
        """Whether a chat session is open right now (asked lazily).

        With no provider registered the answer is ``False``. A provider that
        raises is treated as "session active": an unknown state must never
        allow a pending selection to interrupt a real conversation.
        """
        provider = self._session_active_provider
        if provider is None:
            return False
        try:
            return bool(provider())
        except Exception:  # noqa: BLE001 - a broken check must not break the refresh
            return True

    # -- external access ----------------------------------------------------

    @property
    def artifacts(self) -> tuple:
        """The artifacts Core reported in the last successful query."""
        return tuple(self._artifacts)

    @property
    def selected_artifact(self) -> Optional[LocalArtifact]:
        """The artifact currently selected by the user, if any."""
        return self._selected

    def set_enabled(self, enabled: bool) -> None:
        """Enable or disable the explicit refresh action."""
        self._button.setEnabled(enabled)

    def invalidate(self) -> None:
        """Drop pending results (window close / Core shutdown)."""
        self._service.invalidate()
        self._pending_selection = None
        self._artifacts = []
        self._selected = None
        self._http_populated = False
        self._list.clearContents()
        self._list.setRowCount(0)
        self._list.setEnabled(False)
        self._set_detail(None)
        self._store = None
        self._store_label.setText("Almacén local: sin consultar")
        self._inventory_state = "idle"
        self._render_inventory()


__all__ = [
    "LocalLibraryView",
    "artifact_lines",
    "store_state_lines",
    "store_state_text",
]
