# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Local GGUF conversation history embedded in Chat."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QRunnable, Qt, QThreadPool, Signal
from PySide6.QtWidgets import (
    QFrame, QLabel, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QVBoxLayout, QWidget,
)

from castlearq_desktop.core.download_service import LocalArtifact
from castlearq_desktop.core.execution_info import GenerationMetrics
from castlearq_desktop.ui.history_time import local_history_time
from castlearq_desktop.ui.chat_context import ContextComboBox
from castlearq_desktop.ui.chat_metrics import format_generation_metrics
from castlearq_desktop.ui.chat_transcript import ChatTranscript
from castlearq_desktop.ui.styles import action_button, text_label
from castlearq_desktop.storage.conversation_store import ConversationStore, ConversationStoreError


class _HistoryRunnable(QRunnable):
    """A Python runnable whose wrapper Qt invalidates when the pool deletes it."""

    def __init__(self, work: Callable[[], None]) -> None:
        super().__init__()
        self._work = work

    def run(self) -> None:
        self._work()


class ChatHistory(QFrame):
    open_requested = Signal(object)
    delete_requested = Signal(str)
    resume_requested = Signal(object, object, object, object)
    new_requested = Signal()
    idle = Signal()
    write_failed = Signal(str)
    preview_changed = Signal(object)
    _finished = Signal(object, object, bool)

    def __init__(self, store: ConversationStore, parent: QWidget) -> None:
        super().__init__(parent)
        self._store = store
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._pending = 0
        self._finished.connect(self._complete, Qt.ConnectionType.QueuedConnection)
        self._active_id = None
        self._displayed_id = None
        self._available_artifacts: dict[tuple, LocalArtifact] | None = None
        self._selection: tuple[dict, list[dict]] | None = None
        self._core_ready = False
        self._session_open = False
        self._resuming = False
        self._resume_error = ""
        self._unsaved: dict[str, Callable] = {}

        self.setProperty("role", "card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        new = action_button("＋  Nuevo chat", "primary")
        new.clicked.connect(self.new_requested)
        layout.addWidget(new)
        layout.addWidget(text_label("CONVERSACIONES RECIENTES", "group", wrap=True))
        self.entries = QListWidget(self)
        self.entries.setAccessibleName("Conversaciones guardadas")
        self.entries.setWordWrap(True)
        self.entries.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.entries.currentItemChanged.connect(self._select)
        layout.addWidget(self.entries, 1)
        self.empty_label = text_label("Aún no hay conversaciones guardadas.", "caption", wrap=True)
        layout.addWidget(self.empty_label)
        self.delete_button = QPushButton("Eliminar historial", self)
        self.delete_button.setEnabled(False)
        self.delete_button.hide()
        self.delete_button.clicked.connect(self._confirm_delete)
        layout.addWidget(self.delete_button)
        self.resume_button = QPushButton("Continuar conversación", self)
        self.resume_button.setEnabled(False)
        self.resume_button.hide()
        self.resume_button.clicked.connect(self._resume_selected)
        self.context_combo = ContextComboBox(self)
        self.context_combo.setAccessibleName("Ventana de contexto para continuar")
        self.context_combo.setPlaceholderText("Elige la ventana de contexto")
        self.context_combo.currentTextChanged.connect(self._update_resume_controls)
        self.context_combo.hide()
        self._context_choice = None
        self._has_context_choices = False
        layout.addWidget(self.context_combo)
        layout.addWidget(self.resume_button)
        self.notice = QLabel(self)
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        self.retry_button = QPushButton("Reintentar guardado", self)
        self.retry_button.clicked.connect(self._retry)
        self.retry_button.hide()
        layout.addWidget(self.retry_button)
        self.details = QLabel(self)
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setWordWrap(True)
        layout.addWidget(self.details)
        self.resume_status = QLabel(self)
        self.resume_status.setTextFormat(Qt.TextFormat.PlainText)
        self.resume_status.setWordWrap(True)
        layout.addWidget(self.resume_status)
        self.saved_metrics = QLabel(self)
        self.saved_metrics.setTextFormat(Qt.TextFormat.PlainText)
        self.saved_metrics.setWordWrap(True)
        self.saved_metrics.hide()
        layout.addWidget(self.saved_metrics)
        self.transcript = ChatTranscript(self)
        self.transcript.setAccessibleName("Mensajes guardados")
        layout.addWidget(text_label("Historial local", "caption"))

    @property
    def pending(self) -> bool:
        return self._pending > 0

    @property
    def has_unsaved(self) -> bool:
        return bool(self._unsaved)

    def _submit(self, operation: Callable, done: Callable) -> None:
        self._pending += 1

        def run() -> None:
            try:
                result = operation()
            except (ConversationStoreError, OSError, ValueError):
                self._finished.emit(done, None, False)
            else:
                self._finished.emit(done, result, True)

        self._pool.start(_HistoryRunnable(run))

    def _complete(self, done: Callable, result: object, ok: bool) -> None:
        self._pending -= 1
        done(result, ok)
        if not self.pending:
            self.idle.emit()

    def save(self, cid: str, messages: tuple, metadata: dict) -> None:
        def operation() -> None:
            self._store.save_conversation(cid, messages, **metadata)

        self._unsaved[cid] = operation
        self._save(cid, operation)
        self._update_resume_controls()

    def _save(self, cid: str, operation: Callable) -> None:
        def done(_result: object, ok: bool) -> None:
            if self._unsaved.get(cid) is operation:
                if ok:
                    self._unsaved.pop(cid)
                else:
                    message = "No se pudo guardar la conversación. Puedes reintentar desde Historiales."
                    self.notice.setText(message)
                    self.write_failed.emit(message)
            self.retry_button.setVisible(self.has_unsaved)
            self._update_resume_controls()
            if ok and not self.has_unsaved:
                self.notice.clear()
            if ok and self.isVisible():
                self.refresh()

        self._submit(operation, done)

    def _retry(self) -> None:
        for cid, operation in tuple(self._unsaved.items()):
            self._save(cid, operation)

    def set_active(self, cid: str | None) -> None:
        self._active_id = cid
        self._update_resume_controls()
        for index in range(self.entries.count()):
            self._label_entry(self.entries.item(index))

    def read_recent(self, callback: Callable) -> None:
        """Share the history worker with Inicio without mutating history widgets."""
        path = self._store.database_path
        if not path or not Path(path).exists():
            callback([], True)
            return
        self._submit(self._store.list_conversations, callback)

    def refresh(self) -> None:
        def done(rows: object, ok: bool) -> None:
            if not ok:
                self.notice.setText("No se pudo leer la lista de conversaciones.")
                return
            selected = self.entries.currentItem()
            current_id = selected.data(Qt.ItemDataRole.UserRole)["id"] if selected else None
            self.entries.blockSignals(True)
            try:
                self.entries.clear()
                for row in rows:
                    item = QListWidgetItem(self.entries)
                    item.setData(Qt.ItemDataRole.UserRole, row)
                    self._label_entry(item)
                    if row["id"] == current_id:
                        self.entries.setCurrentItem(item)
            finally:
                self.entries.blockSignals(False)
            self.empty_label.setVisible(self.entries.count() == 0)
            current = self.entries.currentItem()
            self.delete_button.setEnabled(current is not None)
            self.delete_button.setVisible(current is not None)
            if current is None:
                self.clear_preview()
            elif self._displayed_id == current_id:
                self.show_conversation(current.data(Qt.ItemDataRole.UserRole))

        self._submit(self._store.list_conversations, done)

    def _label_entry(self, item: QListWidgetItem) -> None:
        row = item.data(Qt.ItemDataRole.UserRole)
        marker = " (activa)" if row["id"] == self._active_id else ""
        title = row["title"] or row["model_id"] or "Conversación"
        item.setText(f"{title}{marker}\n{local_history_time(row['updated_at'])}")

    def _select(self, item: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        self.delete_button.setEnabled(item is not None)
        self.delete_button.setVisible(item is not None)
        self.clear_preview()
        if item is not None:
            self.open_requested.emit(item.data(Qt.ItemDataRole.UserRole))

    def clear_preview(self) -> None:
        self._displayed_id = None
        self._selection = None
        self._resume_error = ""
        self.details.clear()
        self.saved_metrics.hide()
        self.transcript.clear()
        self.preview_changed.emit(None)
        self._update_resume_controls()

    def set_available_artifacts(self, artifacts) -> None:
        if artifacts is None:
            self._available_artifacts = None
        else:
            catalog = {}
            ambiguous = set()
            for artifact in artifacts:
                if not artifact.is_present:
                    continue
                identity = (artifact.model_id, artifact.artifact_id, artifact.content_id)
                if identity in catalog and (
                    artifact.backend == "openvino" or catalog[identity].backend == "openvino"
                ):
                    ambiguous.add(identity)
                catalog[identity] = artifact
            self._available_artifacts = {
                identity: artifact for identity, artifact in catalog.items() if identity not in ambiguous
            }
        self._update_resume_controls()

    def set_core_ready(self, ready: bool) -> None:
        self._core_ready = ready
        self._update_resume_controls()

    def set_session_open(self, opened: bool) -> None:
        self._session_open = opened
        self._update_resume_controls()

    def set_resume_progress(self, in_progress: bool, error: str = "") -> None:
        self._resuming = in_progress
        self._resume_error = error
        self._update_resume_controls()

    def _resume_candidate(self, row: dict) -> tuple[LocalArtifact | None, str]:
        if row["id"] == self._active_id:
            return None, "Sesión activa."
        if row["backend"] not in ("gguf", "openvino"):
            return None, "Historial disponible para lectura."
        identity = (row["model_id"], row["artifact_id"], row["content_id"])
        if not all(identity):
            return None, "Falta la identidad del artefacto original. Historial disponible para lectura."
        catalog = self._available_artifacts
        if catalog is not None and identity not in catalog:
            return None, "El artefacto original no está disponible en la biblioteca local."
        if not self._core_ready:
            return None, "Core está desconectado. Historial disponible para lectura."
        if catalog is None:
            return None, "No se ha podido confirmar el artefacto original con Core."
        artifact = catalog[identity]
        if artifact.execution_available is False:
            return None, "Core bloquea la ejecución de este artefacto."
        if row["backend"] == "gguf" and artifact.backend == "openvino":
            return None, "El artefacto original no coincide con el motor guardado."
        if not (artifact.chat_restore_supported or artifact.gguf_chat):
            return None, "Core no anuncia la restauración para este artefacto."
        device = row["device"]
        if row["backend"] == "openvino":
            if artifact.backend != "openvino" or artifact.format != "OpenVINO IR" or not artifact.is_verified:
                return None, "Core no confirma el artefacto OpenVINO original."
            if device not in artifact.openvino_chat_devices:
                return None, "El dispositivo OpenVINO original no está disponible."
        elif artifact.gguf_chat is not None and device != artifact.gguf_chat.device.identifier:
            return None, "El dispositivo original no está disponible en esta oferta."
        elif device != "CPU":
            fingerprint = row["device_fingerprint"]
            if not fingerprint:
                return None, "Falta la identidad PCI original de Vulkan. Historial disponible para lectura."
            vulkan = artifact.observed_vulkan_device
            if vulkan is None or vulkan.device_fingerprint != fingerprint:
                return None, "El dispositivo Vulkan original no está disponible."
        if self._session_open:
            return None, "Cierra la sesión activa para continuar esta conversación."
        if row["id"] in self._unsaved:
            return None, "Guarda los turnos pendientes antes de continuar."
        return artifact, "Continuación disponible."

    def _update_resume_controls(self) -> None:
        artifact, status = self._resume_candidate(self._selection[0]) if self._selection else (None, "")
        if artifact is not None and artifact.backend != "openvino":
            row, _ = self._selection
            device = "CPU" if row["device"] == "CPU" else artifact.observed_vulkan_device.identifier
            saved = row.get("context_size")
            offer = artifact.gguf_chat
            choice = (row["id"], device, artifact.chat_context, saved, offer)
            if choice != self._context_choice:
                self._context_choice = choice
                self._has_context_choices = (
                    self.context_combo.set_requested_default(offer.default_context_tokens, saved)
                    if offer is not None and artifact.chat_context is None else
                    self.context_combo.set_choices(
                        artifact.chat_context, device,
                        saved, announced_default=offer.default_context_tokens if offer is not None else None,
                    )
                )
            if self._has_context_choices and self.context_combo.selected_context() is None:
                status = self.context_combo.context_hint() or "Elige una ventana de contexto habilitada."
            elif not self._has_context_choices and saved not in (None, 1024):
                status = "Core no anuncia un perfil compatible con el contexto guardado."
                artifact = None
        else:
            self._context_choice = None
            self._has_context_choices = False
        self.context_combo.setVisible(self._has_context_choices)
        self.context_combo.setEnabled(artifact is not None and not self._resuming)
        can_resume = artifact is not None and (not self._has_context_choices or self.context_combo.selected_context() is not None)
        if self._resuming:
            status = "Preparando la continuación…"
        self.resume_button.setEnabled(can_resume and not self._resuming)
        self.resume_button.setVisible(self._selection is not None)
        hint = self.context_combo.context_hint() if self._has_context_choices else ""
        self.resume_status.setText("\n".join(filter(None, (self._resume_error, status, hint if hint != status else ""))))

    def _resume_selected(self) -> None:
        if self._selection is None or not self.resume_button.isEnabled():
            return
        row, messages = self._selection
        artifact, _ = self._resume_candidate(row)
        if artifact is not None:
            context = self.context_combo.selected_context() if self._has_context_choices else None
            self.resume_requested.emit(row, messages, artifact, context)

    def show_conversation(self, row: dict) -> None:
        cid = self._displayed_id = row["id"]
        self._selection = None
        self._update_resume_controls()

        def done(messages: object, ok: bool) -> None:
            if cid != self._displayed_id:
                return
            if not ok:
                self.notice.setText("No se pudo recuperar la conversación.")
                return
            if not messages:
                self.details.setText("La conversación ya no está disponible.")
                return
            model = row["model_id"] or "Modelo desconocido"
            artifact = row["artifact_filename"] or "Artefacto desconocido"
            title = row["title"] or model
            configuration = [row.get("backend"), row.get("device"), row.get("quantization")]
            context = row.get("context_size")
            configuration.append("Contexto desconocido" if context is None else f"Último contexto confirmado: {context} tokens")
            if row.get("max_tokens") is not None:
                configuration.append(f"{row['max_tokens']} tokens máximos en el último turno")
            self.details.setText("\n".join(filter(None, (
                title, f"{model} · {artifact}", " · ".join(filter(None, configuration)),
            ))))
            self._selection = (row, messages)
            self._update_resume_controls()
            last = next((message for message in reversed(messages) if message["role"] == "assistant"), None)
            if last is not None:
                metrics = GenerationMetrics.from_payload(last.get("runtime_metrics"))
                self.saved_metrics.setText(f"Última respuesta guardada · {format_generation_metrics(metrics)}")
            self.saved_metrics.setVisible(last is not None)
            labels = {"user": "Tú", "assistant": "Asistente"}
            self.transcript.clear()
            for message in messages:
                text = message["content"]
                if message is not last and message["role"] == "assistant":
                    metrics = GenerationMetrics.from_payload(message.get("runtime_metrics"))
                    if metrics is not None and metrics.source == "openvino_genai":
                        text += f"\n{format_generation_metrics(metrics)}"
                role = message["role"]
                self.transcript.add_message(labels.get(role, role), text, role, line_break=True)
            self.preview_changed.emit(row)

        self._submit(lambda: self._store.load_conversation(cid, include_generation_settings=True), done)

    def _confirm_delete(self) -> None:
        item = self.entries.currentItem()
        if item is None:
            return
        row = item.data(Qt.ItemDataRole.UserRole)
        title = row["title"] or row["model_id"] or "Conversación"
        answer = QMessageBox.question(
            self, "Eliminar conversación", f"¿Eliminar el historial de «{title}»?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.delete_requested.emit(row["id"])

    def delete(self, cid: str) -> None:
        unsaved = self._unsaved.pop(cid, None)
        self.retry_button.setVisible(self.has_unsaved)

        def done(deleted: object, ok: bool) -> None:
            if not ok:
                if unsaved is not None:
                    self._unsaved[cid] = unsaved
                    self.retry_button.show()
                self.notice.setText("No se pudo eliminar la conversación.")
                return
            self.notice.setText("" if deleted else "La conversación ya no existe.")
            if self._displayed_id == cid:
                self.clear_preview()
            self.refresh()

        self._submit(lambda: self._store.delete_conversation(cid), done)
