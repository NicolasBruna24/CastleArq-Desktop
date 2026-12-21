# Copyright 2026 Nicolas Bruna
#
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Main application window for CastleArq Desktop.

Presents interpreter configuration, the CastleArq Core lifecycle status,
the model catalog explorer, the local artifact library, and the chat view.
It intentionally contains no fake model data and no simulated inference:
everything shown comes from the configured interpreter and Core.
"""

from __future__ import annotations

from collections import Counter
import json
import logging
import os
from pathlib import Path

from PySide6.QtCore import QProcess, QSettings, Qt, QTimer
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from castlearq_desktop import APP_NAME
from castlearq_desktop.ui.styles import action_button, apply_app_theme, brand_icon, text_label
from castlearq_desktop.ui.home_view import HomeView
from castlearq_desktop.ui.system_pages import HardwarePage, SettingsPage, field
from castlearq_desktop.ui.system_pages import GgufProfilePanel
from castlearq_desktop.core.gguf_profile import (
    GgufProfileStoreError,
    build_observed_server,
    build_profile,
    discover,
    validate_profile,
)
from castlearq_desktop.ui.shell import (
    CATALOG, CHAT, DOWNLOADS, HOME, HUB, LIBRARY, OPENVINO, RUNTIME, Sidebar, Workspace,
)
from castlearq_desktop.core.system_snapshot import SystemSnapshot
from castlearq_desktop.core.interpreter_settings import (
    InterpreterSettingsStore,
    create_interpreter_settings,
)
from castlearq_desktop.core.model_catalog import ModelEntry
from castlearq_desktop.core.artifacts_client import fetch_pilot_artifacts
from castlearq_desktop.core.artifact_library_service import ArtifactLibraryService
from castlearq_desktop.core.download_service import (
    LocalLibraryService,
    ModelAcquisitionService,
)

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # runtime stays decoupled from the controller implementation
    from castlearq_desktop.core.startup_controller import StartupController

# Shown while no interpreter path has been explicitly selected.
_NO_SELECTION_TEXT = "Sin intérprete de Python seleccionado."

# Shown in the Core status line before any startup is requested.
_STATUS_IDLE_TEXT = "Core sin iniciar."

#: Logger dedicado al diagnóstico temporal de readiness (solo DEBUG).
_logger = logging.getLogger(__name__)

_LIFECYCLE = {
    "not_started": "Core sin iniciar", "starting": "Iniciando Core",
    "running": "Proceso de Core en ejecución", "stopping": "Deteniendo Core",
    "stopped": "Proceso de Core detenido", "start_failed": "Error al iniciar Core",
    "unexpected_exit": "Core terminó inesperadamente", "shutdown_failed": "Error al detener Core",
}
_SHUTDOWN = {
    "idle": "Sin cierre solicitado", "graceful": "Esperando el cierre de Core",
    "forced": "Detención forzada solicitada", "confirmed": "Cierre completado",
    "failed": "Error de cierre",
}

# Shown in the model selection line while no model is selected.
_NO_MODEL_TEXT = "Ningún modelo seleccionado."

# Shown in the artifact selection line while no installed artifact is selected.
_NO_ARTIFACT_TEXT = "Ningún artefacto local seleccionado."


class MainWindow(QMainWindow):
    """The primary application window."""

    def __init__(
        self,
        parent: QWidget | None = None,
        interpreter_settings: InterpreterSettingsStore | None = None,
        controller: "StartupController | None" = None,
        observed_content_id: str | None = None,
        general_gguf_profile: bool = False,
        private_core_version: str | None = None,
        streaming_profile: bool = False,
        model_hub: bool = False,
        private_identity: dict | None = None,
        auto_start: bool = False,
        gguf_profile_store=None,
        gguf_profile_issues: list | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(brand_icon())
        self.resize(1440, 900)
        self.setMinimumSize(960, 660)
        apply_app_theme(self)

        # Tests inject a fake-backed store; production uses approved QSettings.
        self._interpreter_settings = (
            interpreter_settings
            if interpreter_settings is not None
            else create_interpreter_settings()
        )

        # Optional application controller. When present, the window delegates
        # Core startup/readiness/shutdown orchestration to it instead of owning
        # any process or HTTP concern directly.
        self._controller = controller
        self._observed_content_id = observed_content_id
        self._general_gguf_profile = general_gguf_profile
        self._import_process = None
        self._close_after_import = False
        self._private_core_version = private_core_version
        self._private_identity = private_identity
        self._private_openvino = bool(private_core_version and private_identity and private_identity.get("openvino_runtime"))
        self._waiting_for_openvino = False
        self._auto_start = auto_start
        self._connection_state = "disconnected"
        self._model_hub = None
        self._model_hub_profile = model_hub
        self._hub_provenance = {}
        self._streaming_profile = streaming_profile
        #: Public GGUF/Vulkan profile configuration surface. ``None`` keeps
        #: the private (environment-driven) composition untouched.
        self._gguf_profile_store = gguf_profile_store
        self._gguf_startup_issues = list(gguf_profile_issues or [])
        self._gguf_panel: GgufProfilePanel | None = None
        self._gguf_discovery = None
        self._gguf_detecting = False
        self._gguf_reports: dict = {}
        self._waiting_for_gguf_close = False
        self._waiting_for_history = False
        self._accepted_unsaved_history = False
        self._runtime_readiness_result = None
        self._runtime_readiness_error = None
        self._last_readiness_ready = False
        self._confirmed_core_version = None
        from castlearq_desktop.core.version_admission import capabilities_for_version
        self._core_capabilities = capabilities_for_version(None)

        # Selected catalog model and selected installed artifact are kept
        # apart: they come from two different surfaces of Core.
        self._selected_model = None
        self._selected_artifact = None
        #: Whether the library already received Core's ``GET /v1/artifacts``
        #: results (full artifact identity). When True, the CLI-based library
        #: refresh no longer overwrites the identity-complete view.
        self._http_artifacts_ready = False
        #: Library refresh scheduled by a finished acquisition but not yet
        #: started because another library query was already running.
        self._pending_library_refresh: bool = False
        #: HTTP artifact query (``GET /v1/artifacts``) requested after its
        #: completion but not yet started because the single-flight service
        #: was still busy with an active query.
        self._pending_artifacts_refresh: bool = False
        self._runtime_lifecycle_label = None

        self._sidebar = Sidebar(model_hub=model_hub)
        self._stacked = QStackedWidget(self)
        self._workspace = Workspace(self._sidebar, self._stacked)
        self.setCentralWidget(self._workspace)

        self._interpreter_button = action_button("Seleccionar intérprete de Python…")
        self._interpreter_button.clicked.connect(self._on_select_interpreter)
        self._interpreter_button.setEnabled(private_core_version is None)
        self._interpreter_label = text_label(
            self._interpreter_settings.load() or _NO_SELECTION_TEXT, "caption", wrap=True,
        )
        self._interpreter_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._status_label = text_label(_STATUS_IDLE_TEXT, "caption", wrap=True)
        self._status_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._model_status_label = text_label(_NO_MODEL_TEXT, "caption", wrap=True)
        self._artifact_status_label = text_label(_NO_ARTIFACT_TEXT, "caption", wrap=True)
        self._start_button = action_button("Iniciar Core")
        self._start_button.clicked.connect(self._on_start)
        self._stop_button = action_button("Cerrar Desktop y detener Core")
        self._stop_button.clicked.connect(self.close)
        self._advanced_start = action_button("Iniciar Core")
        self._advanced_start.clicked.connect(self._on_start)

        self._home = HomeView(self._start_button, private_core=private_core_version is not None)
        self._home.chat_requested.connect(lambda: self._sidebar.setCurrentRow(CHAT))
        self._home.discover_requested.connect(lambda: self._sidebar.setCurrentRow(HUB if model_hub else CATALOG))
        self._home.library_requested.connect(lambda: self._sidebar.setCurrentRow(LIBRARY))
        self._home.runtime_requested.connect(lambda: self._sidebar.setCurrentRow(RUNTIME))
        self._system_probes = {
            name: SystemSnapshot(self, command=name) for name in ("detect", "runtime", "openvino")
        }
        self._system_reports = {}
        self._system_refreshing = False
        self._store_probe = SystemSnapshot(self, command="store")
        self._store_probe.finished.connect(self._set_store)
        for name, probe in self._system_probes.items():
            probe.finished.connect(lambda report, name=name: self._on_system_report(name, report))
        self._stacked.addWidget(self._home)
        catalog = self._build_models_page()
        if model_hub:
            catalog_page = QWidget()
            catalog_layout = QVBoxLayout(catalog_page)
            catalog_layout.setContentsMargins(20, 14, 20, 14)
            back = action_button("‹  Volver a Model Hub", "link")
            back.clicked.connect(lambda: self._sidebar.setCurrentRow(HUB))
            catalog_layout.addWidget(back, 0, Qt.AlignmentFlag.AlignLeft)
            catalog_layout.addWidget(catalog, 1)
            catalog = catalog_page
        self._stacked.addWidget(catalog)
        self._stacked.addWidget(self._build_library_page())
        self._stacked.addWidget(self._build_chat_page())
        self._stacked.addWidget(self._build_runtime_page())
        self._stacked.addWidget(self._build_openvino_page())
        self._stacked.addWidget(self._build_settings_page())
        if model_hub:
            from castlearq_desktop.ui.model_hub_view import ModelHubView

            self._model_hub = ModelHubView(self)
            self._stacked.addWidget(self._model_hub)
            self._model_hub.acquired.connect(self._on_hub_acquired)
            self._model_hub.library_requested.connect(self._open_acquired_library)
            self._model_hub.discover_requested.connect(lambda: self._sidebar.setCurrentRow(HUB))
            self._model_hub.curated_requested.connect(lambda: self._sidebar.setCurrentRow(CATALOG))
            self._model_hub.downloads_requested.connect(lambda: self._sidebar.setCurrentRow(DOWNLOADS))

        self._sidebar.currentRowChanged.connect(self._on_sidebar_page_changed)
        self._sidebar.setCurrentRow(HOME)
        self._present_connection("disconnected")
        self._connect_controller()
        if self._private_identity:
            self._store_probe.refresh(self._interpreter_settings.load())

    def _build_chat_page(self) -> QWidget:
        """Build the chat section as a standalone page container."""
        try:
            from castlearq_desktop.core.chat_service import ChatService
            from castlearq_desktop.storage.conversation_store import ConversationStore
            from castlearq_desktop.ui.chat_view import ChatView
        except ImportError:  # Chat is optional
            self._chat_view = QLabel("Chat unavailable.")
            return self._chat_view
        else:
            self._chat_service = ChatService(parent=self, streaming_profile=self._streaming_profile)
            self._chat_service.busy_changed.connect(self._resume_close_after_run)
            self._chat_service.close_failed.connect(self._on_chat_close_failed)
            self._chat_service.session_work_drained.connect(self._resume_close_after_run)
            self._chat_view = ChatView(
                service=self._chat_service, store=ConversationStore.for_desktop(), parent=self,
                prefer_large_gguf_chat=self._private_core_version is not None,
                streaming_profile=self._streaming_profile,
                general_gguf_profile=self._general_gguf_profile,
                preferences=QSettings() if self._general_gguf_profile else None,
            )
            self._chat_view.history_panel.idle.connect(self._resume_close_after_history)
            self._chat_view.session_closed.connect(self._on_chat_session_closed)
            self._chat_view.change_model_requested.connect(lambda: self._sidebar.setCurrentRow(LIBRARY))
            self._chat_view.discover_requested.connect(
                lambda: self._sidebar.setCurrentRow(HUB if self._model_hub_profile else CATALOG)
            )
            self._chat_view.start_core_requested.connect(lambda: self._sidebar.setCurrentRow(HOME))
            if hasattr(self._local_library, "set_session_active_provider"):
                self._local_library.set_session_active_provider(
                    lambda: bool(getattr(self._chat_view, "has_session", False))
                )
            return self._chat_view

    def _on_select_interpreter(self) -> None:
        """Persist an explicitly chosen interpreter path; cancel is a no-op.

        Only a non-empty absolute path from the dialog is accepted. Cancelling
        leaves the previous selection untouched and never starts Core.
        """
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Seleccionar intérprete de Python",
            "",
            "Todos los archivos (*)",
        )
        if not path:
            return  # cancelled: no new selection; Core is not started
        if not os.path.isabs(path):
            return  # non-absolute selections are rejected before persistence
        self._interpreter_settings.save(path)
        self._interpreter_label.setText(path)

    # -- Model selection (new Phase 2) -------------------------------------
    def _on_model_selected(self, entry: ModelEntry) -> None:
        """Forward the user-selected model to MainWindow for display.

        Browsing the catalog never touches the chat conversation: the
        session belongs to the installed artifact, and only changing
        that artifact (via ``ChatView.set_artifact``) closes it.
        """
        self._selected_model = entry
        self._model_status_label.setText(
            f"Modelo seleccionado: {entry.name} ({entry.model_id})"
        )

    def _on_model_unselected(self) -> None:
        """Clear the current selection in MainWindow.

        Deselecting a catalog model also leaves any open chat session
        untouched, for the same reason as ``_on_model_selected``.
        """
        self._selected_model = None
        self._model_status_label.setText(_NO_MODEL_TEXT)

    # -- Local library (installed artifacts) --------------------------------
    def _on_artifact_selected(self, artifact) -> None:
        """Report the selected installed artifact in its own line.

        The catalog selection keeps its own line: selecting an installed
        artifact never erases the catalog selection, and vice versa.
        """
        self._selected_artifact = artifact
        self._artifact_status_label.setText(
            f"Artefacto instalado: {artifact.filename} ({artifact.model_id})"
        )
        chat_view = getattr(self, "_chat_view", None)
        if chat_view is not None and hasattr(chat_view, "set_artifact"):
            chat_view.set_artifact(artifact)

    def _on_artifact_refreshed(self, previous, artifact) -> None:
        """Reconcile the selected offer without replacing a restored Chat artifact."""
        self._selected_artifact = artifact
        self._chat_view.set_artifact(artifact, previous_offer=previous)

    def _on_artifact_unselected(self) -> None:
        """Clear the selected installed artifact."""
        self._selected_artifact = None
        self._artifact_status_label.setText(_NO_ARTIFACT_TEXT)
        chat_view = getattr(self, "_chat_view", None)
        if chat_view is not None and hasattr(chat_view, "set_artifact"):
            chat_view.set_artifact(None)

    def _on_open_chat_requested(self, artifact) -> None:
        """Transfer the selected artifact to Chat and navigate there."""
        chat_view = getattr(self, "_chat_view", None)
        if chat_view is not None and hasattr(chat_view, "set_artifact"):
            chat_view.set_artifact(artifact)
        index = self._stacked.indexOf(chat_view) if chat_view is not None else -1
        self._sidebar.setCurrentRow(index if index >= 0 else 0)

    def _on_open_openvino_requested(self, artifact) -> None:
        """Transfer the selected artifact's identity to OpenVINOView and navigate.

        Only an artifact Core reports with backend ``openvino`` may be sent to
        the OpenVINO inference flow: a GGUF artifact must never be executed
        through OpenVINO, and vice versa.
        """
        view = getattr(self, "_openvino_view", None)
        if view is None:
            return
        if getattr(artifact, "backend", None) != "openvino":
            self._artifact_status_label.setText(
                "El artefacto no es de backend OpenVINO."
            )
            return
        if view is not None and hasattr(view, "set_selected_model"):
            view.set_selected_model(
                getattr(artifact, "model_id", ""),
                getattr(artifact, "format", None),
                artifact_id=getattr(artifact, "artifact_id", None),
                content_id=getattr(artifact, "content_id", None),
            )
        index = self._stacked.indexOf(view) if view is not None else -1
        self._sidebar.setCurrentRow(index if index >= 0 else 0)

    def _on_chat_session_closed(self) -> None:
        """React to a chat session that was closed on Core."""
        return

    def _on_acquisition_failed(self, message: str) -> None:
        """React to a failed acquisition (both visible in the explorer and here)."""
        library = getattr(self, "_local_library", None)
        if library is not None:
            library.clear_pending_selection()
        service = getattr(self, "_local_library_service", None)
        if service is not None:
            service.invalidate()

    def _on_acquisition_finished(self, result) -> None:
        """Refresh the local library after an acquisition ended.

        The refresh is asynchronous and never blocks the GUI thread; it is
        skipped when another query is already running, so no duplicate
        query is ever started. The library reports Core's own store state,
        so a successful transfer is never presented as verified here.

        When the acquisition really succeeded, fully identifies its
        artifact and would not interrupt an active conversation, that
        artifact is scheduled as the library's pending selection: it is
        applied only if Core's own results actually contain it (and never
        before the chat session question is settled). A failed or
        incomplete result clears any pending request instead. If no new
        query can start, the pending request is kept for the query already
        in course — the refresh is not assumed to have happened.
        """
        library = getattr(self, "_local_library", None)
        if library is None:
            return
        service = getattr(self, "_local_library_service", None)
        if service is None:
            return
        chat_view = getattr(self, "_chat_view", None)
        session_active = bool(getattr(chat_view, "has_session", False))
        succeeded = bool(getattr(result, "succeeded", False))
        model_id = getattr(result, "model_id", None)
        filename = getattr(result, "filename", None)
        if succeeded and model_id and filename and not session_active:
            # AcquisitionResult exposes no quantization; the identity Core
            # reported (model_id + filename) is passed without guessing.
            library.set_pending_selection(model_id, filename)
        else:
            library.clear_pending_selection()
        self._schedule_library_refresh(service)

    def _schedule_library_refresh(self, service) -> None:
        """Start a library refresh if possible; remember one pending request.

        If a query is already running, remember the request and consume it
        once that query finishes (via ``_on_local_library_finished``).
        Avoids duplicates and never loses a scheduled refresh.
        """
        if self._pending_library_refresh:
            return
        if service.is_busy:
            self._pending_library_refresh = True
            return
        if service.refresh():
            return
        # The refresh did not start (shutting down): the pending request
        # stays for the query in course; invalidate() clears it.
        return

    def _on_local_library_finished(self, artifacts, store=None) -> None:
        """Show Core's complete artifact list in the explorer's detail.

        ``LocalLibraryService.finished`` only fires for a correct query (a
        failed one travels through ``failed``), so the explorer never
        presents an invented answer, and this handler starts no query of
        its own. The library view consumes the same signal as before; this
        is an additional consumer.
        """
        if self._model_hub is not None and self._core_is_ready():
            self._local_library.set_store(store)
            if store is not None:
                self._set_store(store)
        explorer = getattr(self, "_model_explorer", None)
        if explorer is not None and hasattr(explorer, "set_local_artifacts"):
            explorer.set_local_artifacts(artifacts)
        if not self._http_artifacts_ready and not self._private_openvino:
            self._set_openvino_artifacts(artifacts)
        if self._pending_library_refresh:
            self._pending_library_refresh = False
            service = getattr(self, "_local_library_service", None)
            if service is not None and not service.is_busy:
                service.refresh()

    def _set_openvino_artifacts(self, artifacts) -> None:
        view = getattr(self, "_openvino_view", None)
        if view is None or not hasattr(view, "set_models"):
            return
        ir = [entry for entry in artifacts or () if getattr(entry, "backend", None) == "openvino"
              and (getattr(entry, "format", None) or "").casefold() == "openvino ir"]
        if self._private_openvino:
            ir = [entry for entry in ir if getattr(entry, "state", None) == "verified"
                  and entry.artifact_id and entry.content_id]
        counts = Counter(entry.model_id for entry in ir)
        view.set_models(
            list(counts), {entry.model_id: "OpenVINO IR" for entry in ir},
            ambiguous_model_ids={model_id for model_id, count in counts.items() if count > 1},
            artifacts=ir,
        )

    def _on_local_library_started(self) -> None:
        view = getattr(self, "_openvino_view", None)
        if not self._http_artifacts_ready and view is not None and hasattr(view, "set_loading"):
            view.set_loading()

    def _on_local_library_failed(self, message: str) -> None:
        if self._model_hub is not None and self._core_is_ready():
            self._local_library.set_store(None)
        view = getattr(self, "_openvino_view", None)
        if not self._http_artifacts_ready and view is not None and hasattr(view, "set_load_error"):
            view.set_load_error(message)
        if self._pending_library_refresh:
            self._pending_library_refresh = False
            service = getattr(self, "_local_library_service", None)
            if service is not None and not service.is_busy:
                self._schedule_library_refresh(service)

    # -- Core artifact catalog (GET /v1/artifacts) --------------------------

    def _on_artifacts_started(self) -> None:
        if self._core_is_ready():
            self._home.set_inventory("loading")
        if self._model_hub is not None:
            self._local_library.show_http_loading()

    def _open_acquired_library(self, result) -> None:
        from castlearq_desktop.core.model_hub_client import Selection

        selection = Selection.parse(result.get("selection") or {})
        identity = result.get("artifact_id"), result.get("content_id")
        if selection and result.get("model_id") and all(identity):
            self._local_library.clear_filter()
            self._local_library.set_pending_selection(
                result["model_id"], selection.filename, artifact_id=identity[0], content_id=identity[1],
            )
        if self._sidebar.currentRow() == LIBRARY:
            self._refresh_hub_library()
        else:
            self._sidebar.setCurrentRow(LIBRARY)

    def _on_hub_acquired(self, result) -> None:
        from castlearq_desktop.core.model_hub_client import Selection

        selection = Selection.parse(result.get("selection") or {})
        artifact_id, content_id = result.get("artifact_id"), result.get("content_id")
        if selection and artifact_id and content_id:
            self._hub_provenance[artifact_id, content_id] = selection, result.get("source_checksum")
        service = self._artifact_library_service
        service.invalidate()
        service.refresh()

    def _on_artifacts_finished(self, entries, error=None) -> None:
        """Publish Core's ``GET /v1/artifacts`` results in the local library.

        These entries carry the full artifact identity
        (``artifact_id`` / ``content_id`` / ``format`` / ``backend``) and take
        precedence over the CLI-based library view once they arrive.
        """
        self._consume_pending_artifacts_refresh()
        library = getattr(self, "_local_library", None)
        if library is None:
            return
        if error:
            self._on_artifacts_failed(error)
            return
        if self._model_hub is not None and not self._core_is_ready():
            return
        self._http_artifacts_ready = True
        self._set_openvino_artifacts(entries)
        if hasattr(library, "set_http_artifacts"):
            if self._hub_provenance:
                from dataclasses import replace

                entries = tuple(
                    replace(entry, repository=entry.repository or acquisition[0].repository,
                            revision=entry.revision or acquisition[0].revision,
                            source_checksum=entry.source_checksum or acquisition[1])
                    if (acquisition := self._hub_provenance.get((entry.artifact_id, entry.content_id)))
                    else entry for entry in entries
                )
            library.set_http_artifacts(entries)
            self._set_history_artifacts(library.artifacts)
            if self._core_is_ready():
                count = len(library.artifacts)
                self._home.set_inventory("available" if count else "empty", count)
        else:
            # Fallback: keep the previous CLI-based content unchanged.
            pass

    def _set_history_artifacts(self, artifacts) -> None:
        panel = getattr(getattr(self, "_chat_view", None), "history_panel", None)
        if panel is not None:
            panel.set_available_artifacts(artifacts)
        view = getattr(self, "_chat_view", None)
        if hasattr(view, "set_inventory"):
            view.set_inventory(artifacts)

    def _on_artifacts_failed(self, message: str) -> None:
        self._consume_pending_artifacts_refresh()
        if self._core_is_ready():
            self._home.set_inventory("error")
        if self._model_hub is not None:
            self._local_library.show_http_error(message)
        self._invalidate_artifact_offers()
        status = getattr(self, "_artifact_status_label", None)
        if status is not None:
            status.setText(f"Artefactos: {message}")

    def _invalidate_artifact_offers(self) -> None:
        self._http_artifacts_ready = False
        self._set_history_artifacts(None)
        library = getattr(self, "_local_library", None)
        if library is not None:
            library.invalidate_http_capabilities()

    # -- Core startup / readiness / shutdown (delegated to the controller) --
    def _present_connection(self, state, version=None):
        self._connection_state = state
        self._hardware_page.set_connection(state, refresh_allowed=bool(self._private_identity))
        self._settings_page.set_connection(state, version)
        self._update_runtime_view()
        caption, tone = self._home.set_core(state, version)
        self._workspace.set_connection(f"Core · {caption}", tone)
        can_start = self._controller is not None and state in {"disconnected", "error"}
        self._start_button.setEnabled(can_start)
        self._advanced_start.setEnabled(can_start)
        self._stop_button.setEnabled(self._controller is not None)

    def _connect_controller(self) -> None:
        """Wire controller signals to the status line when a controller exists."""
        if self._controller is None:
            self._start_button.setEnabled(False)
            return
        self._controller.state_changed.connect(self._on_state_changed)
        self._controller.readiness_result.connect(self._on_readiness_result)
        self._controller.readiness_error.connect(self._on_readiness_error)
        if hasattr(self._controller, "start_result"):
            self._controller.start_result.connect(self._show_startup_failure)
        if hasattr(self._controller, "external_core_admitted"):
            self._controller.external_core_admitted.connect(
                self._on_external_core_admitted
            )

    def _refresh_hub_library(self) -> None:
        if self._core_is_ready():
            if self._artifact_library_service.is_busy:
                # The single-flight service refuses a second concurrent query;
                # remember the request and consume it when this one ends, so a
                # post-importation refresh is never lost.
                self._pending_artifacts_refresh = True
            else:
                self._artifact_library_service.refresh()
            if not self._local_library_service.is_busy:
                self._local_library_service.refresh()

    def _consume_pending_artifacts_refresh(self) -> None:
        """Run a refresh deferred while ``GET /v1/artifacts`` was busy.

        Called when the active query completes (success or failure). Clearing
        the flag before refreshing prevents loops and duplicates; the
        single-flight service guarantees no concurrent queries.
        """
        if not self._pending_artifacts_refresh:
            return
        self._pending_artifacts_refresh = False
        if self._core_is_ready():
            self._artifact_library_service.refresh()

    def _on_start(self) -> None:
        """Request a single Core startup through the controller (no-op if none)."""
        if self._controller is None or (self._private_core_version and not self._start_button.isEnabled()):
            return
        self._runtime_readiness_result = self._runtime_readiness_error = None
        self._invalidate_core_capabilities(clear_chat_session=True)
        self._present_connection("preparing")
        result = self._controller.start()
        self._show_startup_failure(result)

    def _show_startup_failure(self, result: object) -> None:
        """Surface a launch/validation failure code and its safe message.

        Preserves the existing lifecycle-state display; only enriches the
        status line when the operation failed and an error is attached to the
        result. Missing error objects, codes, or messages degrade gracefully.
        Only the approved error code and the actionable user message are ever
        shown — never technical context or tracebacks.
        """
        if result is None:
            return
        error = getattr(result, "error", None)
        if error is None and getattr(result, "status", None) != "failed":
            return
        from castlearq_desktop.core.contracts.errors import ErrorCode

        code = error if isinstance(error, ErrorCode) else getattr(error, "code", None)
        label = getattr(code, "value", code)
        message = ""
        if self._private_identity and isinstance(error, ErrorCode):
            message = getattr(result, "detail", None) or ""
        elif error is not None:
            try:
                message = str(error).strip()
            except Exception:
                message = ""
        description = f"No se pudo iniciar Core ({label})." if label else "No se pudo iniciar Core."
        self._status_label.setText(f"{description} {message}" if message else description)
        self._runtime_readiness_error = self._status_label.text()
        self._present_connection("error")

    def _on_state_changed(self, state: object) -> None:
        self._invalidate_core_capabilities(clear_chat_session=True)
        value = getattr(state, "value", state)
        self._status_label.setText(_LIFECYCLE.get(value, "Estado de Core sin verificar"))
        if value in ("starting", "running"):
            self._present_connection("preparing")
        elif value == "stopping":
            self._present_connection("stopping")
        elif value in ("start_failed", "unexpected_exit", "shutdown_failed"):
            self._present_connection("error")
        else:
            self._present_connection("disconnected")

    def _apply_core_capabilities(self, version: object, *, external: bool = False) -> None:
        from castlearq_desktop.core.version_admission import CoreCapabilities, capabilities_for_version

        if self._private_core_version is not None:
            private_ready = version == self._private_core_version and not external
            capabilities = CoreCapabilities(
                chat=private_ready, chat_device=private_ready,
                openvino_inference=bool(private_ready and self._private_openvino and self._controller
                                         and self._controller.private_core_listener_owned),
            )
        else:
            private_ready = False
            capabilities = capabilities_for_version(version if isinstance(version, str) else None)
        self._confirmed_core_version = version if capabilities.chat else None
        self._core_capabilities = capabilities
        chat_view = getattr(self, "_chat_view", None)
        if chat_view is not None:
            if hasattr(chat_view, "set_core_connection"):
                chat_view.set_core_connection(self._core_is_ready())
            chat_view.set_chat_supported(capabilities.chat)
            chat_view.set_chat_device_supported(capabilities.chat_device)
            if hasattr(chat_view, "set_gguf_run_target"):
                chat_view.set_gguf_run_target(
                    self._observed_content_id if private_ready or version == "0.6.2" else None,
                    external=external and version == "0.6.2",
                )
        openvino_view = getattr(self, "_openvino_view", None)
        if openvino_view is not None and hasattr(openvino_view, "set_inference_supported"):
            openvino_view.set_inference_supported(capabilities.openvino_inference)

    def _invalidate_core_capabilities(self, *, clear_chat_session: bool = False) -> None:
        """Fail closed immediately while Core lifecycle/readiness is unsettled."""
        self._last_readiness_ready = False
        for probe in self._system_probes.values():
            probe.cancel()
        self._system_reports.clear()
        self._system_refreshing = False
        self._publish_system_reports()
        view = getattr(self, "_openvino_view", None)
        if self._private_core_version and hasattr(view, "set_models"):
            view.set_models([])
        self._home.set_inventory("disconnected")
        if self._model_hub is not None:
            self._model_hub.set_ready(False)
            self._artifact_library_service.invalidate()
            self._local_library_service.invalidate()
            self._local_library.set_connected(False)
        self._invalidate_artifact_offers()
        chat_view = getattr(self, "_chat_view", None)
        if clear_chat_session and chat_view is not None:
            chat_view.invalidate()
        self._apply_core_capabilities(None)
        if self._catalog_controller is not None:
            self._model_explorer.set_core_ready(False)

    def _core_is_ready(self) -> bool:
        """Return True when the last readiness result was positive."""
        return bool(getattr(self, "_last_readiness_ready", False))

    def _on_readiness_result(self, result: object) -> None:
        _logger.debug(
            "READINESS RESULT ready=%s error_code=%s deadline_expired=%s",
            getattr(result, "ready", None),
            getattr(result, "error_code", None),
            getattr(result, "deadline_expired", None),
        )
        self._runtime_readiness_result = result
        self._runtime_readiness_error = None
        self._last_readiness_ready = bool(getattr(result, "ready", False))
        if not self._last_readiness_ready:
            self._invalidate_core_capabilities(clear_chat_session=True)
            if self._catalog_controller is not None:
                self._model_explorer.set_core_ready(False)
            code = getattr(result, "error_code", None)
            label = getattr(code, "value", code)
            self._status_label.setText(f"Core no está listo ({label or 'causa sin verificar'}).")
            self._runtime_readiness_error = self._status_label.text()
            self._present_connection("error")
            return
        version = getattr(self._controller, "installed_core_version", None)
        if self._model_hub is not None:
            if not self._controller.private_core_listener_owned or version != self._private_core_version:
                self._invalidate_core_capabilities(clear_chat_session=True)
                self._status_label.setText("No se pudo identificar el servidor privado de Core.")
                self._runtime_readiness_error = self._status_label.text()
                self._present_connection("error")
                return
            self._model_hub.set_ready(True)
            self._local_library.set_connected(True)
            self._refresh_hub_library()
        self._apply_core_capabilities(version)
        if self._catalog_controller is not None:
            self._model_explorer.set_core_ready(True)
        self._status_label.setText("Core listo.")
        self._present_connection("connected", version)
        if self._private_identity:
            self._refresh_system()

    def _on_readiness_error(self, exc: object) -> None:
        self._invalidate_core_capabilities(clear_chat_session=True)
        self._status_label.setText(f"No se pudo comprobar la preparación de Core ({exc}).")
        self._runtime_readiness_error = self._status_label.text()
        self._present_connection("error")

    def _on_external_core_admitted(self, version: object) -> None:
        """Apply capabilities only after the existing-instance version gate passes."""
        self._last_readiness_ready = True
        self._apply_core_capabilities(version, external=True)
        if self._catalog_controller is not None:
            self._model_explorer.set_core_ready(True)
        self._status_label.setText("Core listo.")
        self._present_connection("connected", version)

    def _build_settings_page(self) -> QWidget:
        page = self._settings_page = SettingsPage(
            private_version=self._private_core_version, private_identity=self._private_identity,
            autostart=self._auto_start, parent=self,
        )
        page.runtime_button.clicked.connect(lambda: self._sidebar.setCurrentRow(RUNTIME))
        try:
            from castlearq_desktop.core.update_check_controller import UpdateCheckController
            from castlearq_desktop.ui.updates_section import UpdatesSection
        except ImportError:
            self._update_controller = None
            self._updates_section = text_label("Consulta de versiones públicas no disponible.", "muted")
        else:
            self._update_controller = UpdateCheckController(
                interpreter_settings=self._interpreter_settings, parent=self,
            )
            self._updates_section = UpdatesSection(controller=self._update_controller, parent=page)
        page.updates_layout.addWidget(self._updates_section)
        fields = page.advanced_layout
        fields.addWidget(text_label("Intérprete de Python", "muted"))
        fields.addWidget(self._interpreter_label)
        from castlearq_desktop.core.contracts.port_conflict import CORE_HOST, CORE_PORT

        fields.addWidget(text_label(f"Servidor local · {CORE_HOST}:{CORE_PORT}", "caption"))
        for button in (self._interpreter_button, self._advanced_start, self._stop_button):
            fields.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        for label in (self._status_label, self._model_status_label, self._artifact_status_label):
            fields.addWidget(label)
        return page

    def _build_models_page(self) -> QWidget:
        """Build the model explorer section as a standalone page container."""
        try:
            from castlearq_desktop.core.catalog_controller import (
                CatalogController,
            )
            from castlearq_desktop.ui.model_explorer_view import (
                ModelExplorerView,
            )
        except ImportError:  # Model Explorer is optional
            self._catalog_controller = None
            self._model_explorer = QLabel("Model Explorer unavailable.")
            return self._model_explorer
        else:
            self._catalog_controller = CatalogController(
                is_ready=self._core_is_ready,
                parent=self,
            )
            self._model_explorer = ModelExplorerView(
                controller=self._catalog_controller, parent=self
            )
            self._model_explorer.set_downloader(
                ModelAcquisitionService(
                    interpreter_settings=self._interpreter_settings
                )
            )
            self._model_explorer.model_selected.connect(self._on_model_selected)
            self._model_explorer.model_unselected.connect(self._on_model_unselected)
            self._model_explorer.acquisition_finished.connect(
                self._on_acquisition_finished
            )
            self._model_explorer.acquisition_failed.connect(
                self._on_acquisition_failed
            )
            return self._model_explorer

    def _build_library_page(self) -> QWidget:
        """Build the local library section as a standalone page container."""
        try:
            from castlearq_desktop.ui.local_library_view import LocalLibraryView
        except ImportError:  # Local library is optional
            self._local_library = QLabel("Local library unavailable.")
            return self._local_library
        else:
            self._local_library_service = LocalLibraryService(
                interpreter_settings=self._interpreter_settings
            )
            # Full artifact identity (artifact_id / content_id / format /
            # backend) from Core's ``GET /v1/artifacts`` contract.
            self._artifact_library_service = ArtifactLibraryService(
                fetch=fetch_pilot_artifacts if self._streaming_profile else None,
            )
            self._artifact_library_service.started.connect(
                self._on_artifacts_started
            )
            self._artifact_library_service.finished.connect(
                self._on_artifacts_finished
            )
            self._artifact_library_service.failed.connect(
                self._on_artifacts_failed
            )
            self._local_library = LocalLibraryView(
                service=self._local_library_service, parent=self,
                http_refresh=self._refresh_hub_library if self._model_hub_profile else None,
                import_gguf=self._choose_local_gguf if self._general_gguf_profile and self._private_core_version else None,
            )
            self._local_library.artifact_selected.connect(
                self._on_artifact_selected
            )
            self._local_library.artifact_refreshed.connect(
                self._on_artifact_refreshed
            )
            self._local_library.artifact_unselected.connect(
                self._on_artifact_unselected
            )
            self._local_library.open_chat_requested.connect(
                self._on_open_chat_requested
            )
            self._local_library.discover_requested.connect(
                lambda: self._sidebar.setCurrentRow(HUB if self._model_hub_profile else CATALOG)
            )
            self._local_library.open_openvino_requested.connect(
                self._on_open_openvino_requested
            )
            self._local_library_service.finished.connect(
                self._on_local_library_finished
            )
            self._local_library_service.started.connect(
                self._on_local_library_started
            )
            self._local_library_service.failed.connect(
                self._on_local_library_failed
            )
            return self._local_library

    def _choose_local_gguf(self) -> None:
        if not (self._core_is_ready() and self._controller is not None
                and self._controller.private_core_listener_owned and self._private_identity):
            self.statusBar().showMessage("Inicia el Core privado para registrar un archivo GGUF.")
            return
        if self._import_process is not None:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Elegir archivo GGUF local", "", "Modelos GGUF (*.gguf)")
        if path:
            self._import_local_gguf(path)

    def _import_local_gguf(self, path: str) -> None:
        process = self._import_process = QProcess(self)
        process.finished.connect(lambda code, _: self._finish_local_gguf(process, code))
        process.errorOccurred.connect(
            lambda error: self._finish_local_gguf(process, -1)
            if error == QProcess.ProcessError.FailedToStart else None
        )
        self._local_library.set_import_message("Core está registrando el archivo…", busy=True)
        worker = Path(__file__).resolve().parents[1] / "core" / "local_gguf_import.py"
        process.start(self._private_identity["python"], ["-I", "-B", str(worker), path])

    def _finish_local_gguf(self, process: QProcess, code: int) -> None:
        if self._import_process is not process:
            return
        self._import_process = None
        try:
            if code != 0:
                raise ValueError("Core rechazó el archivo")
            result = json.loads(bytes(process.readAllStandardOutput()))["payload"]
            label, content = result["label"], result["content_id"]
            storage = result["storage"]
            if not all(isinstance(value, str) and value for value in (label, content, storage["filename"], storage["path"])):
                raise ValueError("Resultado de importación incompleto")
        except (ValueError, TypeError, KeyError):
            self._local_library.set_import_message("No se pudo registrar el archivo. Selecciona un GGUF individual legible.")
        else:
            self._local_library.set_import_message(f"Registrado por Core · {storage['path']}")
            if not self._close_after_import:
                self._local_library.set_pending_selection(label, storage["filename"], content_id=content)
                self._refresh_hub_library()
        finally:
            process.deleteLater()
            if self._close_after_import:
                self._close_after_import = False
                QTimer.singleShot(0, self.close)

    def _build_runtime_page(self) -> QWidget:
        gguf_panel = None
        if self._gguf_profile_store is not None:
            gguf_panel = GgufProfilePanel(self)
            gguf_panel.detect_requested.connect(self._on_gguf_profile_detect)
            gguf_panel.save_requested.connect(self._on_gguf_profile_save)
            gguf_panel.activation_changed.connect(self._on_gguf_profile_activation)
            self._gguf_panel = gguf_panel
            self._gguf_runtime_probe = SystemSnapshot(self, command="runtime")
            self._gguf_detect_probe = SystemSnapshot(self, command="detect")
            self._gguf_runtime_probe.finished.connect(
                lambda report: self._on_gguf_profile_probe("runtime", report))
            self._gguf_detect_probe.finished.connect(
                lambda report: self._on_gguf_profile_probe("detect", report))
        page = self._hardware_page = HardwarePage(self._refresh_system, self, gguf_panel=gguf_panel)
        fields = page.diagnostic_fields
        self._runtime_lifecycle_label = field(fields, "Ciclo de Core")
        self._runtime_shutdown_label = field(fields, "Estado de cierre")
        self._runtime_pid_label = field(fields, "PID del proceso administrado")
        self._runtime_exit_code_label = field(fields, "Código de salida")
        self._runtime_shutdown_complete_label = field(fields, "Cierre controlado")
        self._runtime_readiness_label = field(fields, "Comprobación de preparación")
        self._runtime_readiness_error_label = field(fields, "Último fallo de inicio")
        if gguf_panel is not None:
            self._refresh_gguf_profile_state()
        return page

    def _update_runtime_view(self) -> None:
        ctrl = self._controller
        lifecycle = getattr(ctrl, "lifecycle_state", None)
        shutdown = getattr(ctrl, "shutdown_state", None)
        self._runtime_lifecycle_label.setText(
            _LIFECYCLE.get(getattr(lifecycle, "value", lifecycle), "Sin proceso administrado")
        )
        shutdown_text = getattr(shutdown, "value", shutdown)
        self._runtime_shutdown_label.setText(_SHUTDOWN.get(shutdown_text, "Sin cierre solicitado"))
        pid = getattr(ctrl, "pid", None)
        self._runtime_pid_label.setText(str(pid) if pid is not None else "Sin PID asignado")
        exit_code = getattr(ctrl, "exit_code", None)
        self._runtime_exit_code_label.setText(str(exit_code) if exit_code is not None else "Sin salida registrada")
        complete = getattr(ctrl, "shutdown_complete", None)
        self._runtime_shutdown_complete_label.setText(
            {True: "Completado", False: "Sin completar"}.get(complete, "Sin comprobar")
        )
        result = self._runtime_readiness_result
        self._runtime_readiness_label.setText(
            ("Listo" if result.ready else "No listo") if result is not None else "Sin comprobar"
        )
        error = self._runtime_readiness_error
        self._runtime_readiness_error_label.setText(str(error) if error else "Sin fallos registrados")
        if error and not self._hardware_page.diagnostics.isChecked():
            self._hardware_page.diagnostics.setChecked(True)

    def _set_store(self, store):
        self._hardware_page.set_store(store)
        self._settings_page.set_store(store)

    def _refresh_system(self):
        if not self._core_is_ready() or not self._private_identity or self._system_refreshing:
            return
        interpreter = self._interpreter_settings.load()
        if not interpreter:
            return
        self._system_reports.clear()
        self._system_refreshing = True
        self._publish_system_reports(loading=True)
        self._hardware_page.refresh.setEnabled(False)
        for probe in self._system_probes.values():
            probe.refresh(interpreter)

    def _on_system_report(self, name, report):
        self._system_reports[name] = report
        self._system_refreshing = len(self._system_reports) < len(self._system_probes)
        self._publish_system_reports(loading=self._system_refreshing)
        self._hardware_page.refresh.setEnabled(
            not self._system_refreshing and self._core_is_ready() and bool(self._private_identity)
        )

    def _publish_system_reports(self, *, loading=False):
        reports = self._system_reports
        detection = reports.get("detect")
        runtime = reports.get("runtime")
        openvino = reports.get("openvino")
        failed = "detect" in reports and detection is None
        waiting_for_detection = loading and "detect" not in reports
        self._hardware_page.set_detection(detection, loading=waiting_for_detection, failed=failed)
        self._home.set_detection(detection, loading=waiting_for_detection, failed=failed,
                                 runtime=runtime, openvino=openvino)
        self._hardware_page.set_runtimes(
            detection, runtime, openvino, loading=loading,
            failed=any(name in reports and reports[name] is None for name in ("runtime", "openvino")),
        )
        self._settings_page.set_runtime(runtime)
        view = getattr(self, "_openvino_view", None)
        if hasattr(view, "set_runtime_report"):
            view.set_runtime_report(openvino, loading=loading and "openvino" not in reports,
                                    failed="openvino" in reports and openvino is None)

    # -- public GGUF/Vulkan profile (Hardware y runtimes) --------------------
    def _gguf_probe_interpreter(self) -> str | None:
        """Return an interpreter able to run the Core probes, or ``None``.

        The saved interpreter setting wins; otherwise the managed environment
        installed by the Desktop installer is used. No interpreter is ever
        guessed from personal paths.
        """
        interpreter = self._interpreter_settings.load()
        if interpreter and os.path.isfile(interpreter) and os.access(interpreter, os.X_OK):
            return interpreter
        from castlearq_desktop.core.managed_environment import (
            managed_environment_root,
            managed_python_executable,
        )
        try:
            candidate = str(managed_python_executable(managed_environment_root()))
        except (OSError, ValueError, RuntimeError):
            return None
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
        return None

    def _refresh_gguf_profile_state(self) -> tuple:
        """Mirror the persisted profile state onto the panel (disk only).

Returns the issues derived from the persisted record so callers can merge
them with fresher findings (for example the ones produced by a detection
run). A saved profile is revalidated even while deactivated: an invalid
record must stay reported instead of silently looking configured.
        """
        panel = self._gguf_panel
        pending = self._gguf_startup_issues
        self._gguf_startup_issues = []
        if panel is None:
            return tuple(pending)
        try:
            profile = self._gguf_profile_store.load()
        except GgufProfileStoreError as error:
            panel.set_status("Configuración no legible", "error")
            panel.set_activation(False, interactive=False)
            panel.show_issues([str(error), *pending])
            return (str(error), *pending)
        if profile is None:
            panel.set_status("Sin configurar", "neutral")
            panel.set_activation(False, interactive=False)
            panel.show_issues(tuple(pending))
            return tuple(pending)
        issues = validate_profile(profile)
        if issues:
            panel.set_status("Configuración inválida · chat Vulkan no activado", "error")
            panel.set_activation(profile.enabled, interactive=True)
            panel.show_issues(tuple(issues))
            return tuple(issues)
        if not profile.enabled:
            panel.set_status("Configurado · inactivo", "neutral")
            panel.set_activation(False, interactive=True)
            panel.show_issues(())
        else:
            panel.set_status("Chat GGUF activado · perfil general Vulkan", "success")
            panel.set_activation(True, interactive=True)
            panel.show_issues(())
        return ()

    def _on_gguf_profile_detect(self) -> None:
        """Run the runtime and detect probes for the public profile."""
        panel = self._gguf_panel
        if panel is None or self._gguf_detecting:
            return
        interpreter = self._gguf_probe_interpreter()
        if interpreter is None:
            panel.show_issues((
                "No hay un intérprete con Core instalado para consultar el "
                "runtime. Completa primero la instalación de Desktop.",
            ))
            return
        self._gguf_detecting = True
        self._gguf_reports = {}
        panel.detect.setEnabled(False)
        panel.notice.setText("Consultando el runtime y los dispositivos instalados…")
        self._gguf_runtime_probe.refresh(interpreter)
        self._gguf_detect_probe.refresh(interpreter)

    def _on_gguf_profile_probe(self, name: str, report) -> None:
        """Accumulate both probe results and project them into the panel."""
        if not self._gguf_detecting:
            return
        self._gguf_reports[name] = report
        if len(self._gguf_reports) < 2:
            return
        self._gguf_detecting = False
        panel = self._gguf_panel
        panel.detect.setEnabled(True)
        discovery = discover(
            self._gguf_reports.get("runtime"),
            self._gguf_reports.get("detect"),
        )
        self._gguf_discovery = discovery
        panel.set_discovery(discovery.devices, discovery.icd_candidates)
        if discovery.available and not discovery.issues:
            version = discovery.version or "versión no informada"
            panel.notice.setText(
                f"Runtime {version} disponible en {discovery.runtime_dir}. "
                "Selecciona un dispositivo y un manifiesto ICD, y guarda la "
                "configuración para verificarla."
            )
        persisted = self._refresh_gguf_profile_state()
        panel.show_issues(tuple(persisted) + tuple(discovery.issues))

    def _on_gguf_profile_save(self) -> None:
        """Verify the current selections and persist the profile record."""
        panel = self._gguf_panel
        if panel is None:
            return
        discovery = self._gguf_discovery
        if discovery is None:
            panel.show_issues(("Ejecuta la detección antes de guardar la configuración.",))
            return
        profile, issues = build_profile(
            discovery,
            device=panel.current_device(),
            icd_path=panel.current_icd(),
        )
        if profile is None:
            panel.show_issues(issues)
            return
        try:
            self._gguf_profile_store.save(profile)
        except OSError as error:
            panel.show_issues((f"No se pudo guardar la configuración: {error}",))
            return
        self._gguf_startup_issues = []
        panel.show_issues(())
        panel.notice.setText(
            "Configuración verificada y guardada. Activa el chat GGUF general "
            "para aplicarla."
        )
        self._refresh_gguf_profile_state()

    def _on_gguf_profile_activation(self, enabled: bool) -> None:
        """Toggle the persisted activation, failing closed on any doubt."""
        panel = self._gguf_panel
        if panel is None:
            return
        try:
            profile = self._gguf_profile_store.load()
        except GgufProfileStoreError:
            self._refresh_gguf_profile_state()
            return
        if profile is None:
            self._refresh_gguf_profile_state()
            panel.show_issues((
                "Guarda primero una configuración verificada del runtime antes "
                "de activar el chat GGUF general.",
            ))
            return
        updated = profile.with_enabled(enabled)
        if enabled:
            issues = validate_profile(updated)
            if issues:
                self._refresh_gguf_profile_state()
                panel.show_issues(issues)
                panel.set_status("Configuración inválida · chat Vulkan no activado", "error")
                return
        try:
            self._gguf_profile_store.save(updated)
        except OSError as error:
            self._refresh_gguf_profile_state()
            panel.show_issues((f"No se pudo guardar la configuración: {error}",))
            return
        server = build_observed_server(updated) if enabled else None
        self._apply_gguf_runtime(server)
        self._refresh_gguf_profile_state()
        if self._gguf_core_active():
            panel.set_status("Se aplicará al reiniciar Desktop", "warning")
            panel.notice.setText(
                "Core está en ejecución con el perfil anterior. No se interrumpió "
                "ninguna conversación: cierra Desktop y vuelve a abrirlo para "
                "aplicar el nuevo perfil."
            )
        else:
            panel.notice.setText(
                "Se aplicará al iniciar Core." if enabled
                else "El chat GGUF general quedó desactivado."
            )

    def _apply_gguf_runtime(self, server) -> None:
        """Propagate a resolved observed runtime to the launch configuration.

        Only reaches the coordinator (and the lazily created manager) when
        Core is not actively running, so an active conversation is never
        touched. The next start attempt launches with the new profile.
        """
        self._general_gguf_profile = server is not None
        controller = self._controller
        coordinator = getattr(controller, "coordinator", None) if controller is not None else None
        if coordinator is not None:
            coordinator.observed_runtime = server
            manager = getattr(coordinator, "manager", None)
            if manager is not None and not self._gguf_core_active():
                manager.observed_runtime = server
        chat_view = getattr(self, "_chat_view", None)
        if chat_view is not None and hasattr(chat_view, "set_general_gguf_profile"):
            chat_view.set_general_gguf_profile(server is not None)

    def _gguf_core_active(self) -> bool:
        """Whether Core is currently being run by this Desktop session."""
        controller = self._controller
        if controller is None:
            return False
        lifecycle = getattr(controller, "lifecycle_state", None)
        value = getattr(lifecycle, "value", lifecycle)
        return value in ("starting", "running", "stopping") or self._core_is_ready()

    def _build_openvino_page(self) -> QWidget:
        try:
            from castlearq_desktop.core.openvino_client import (
                CoreOpenVINOClient,
                default_openvino_base_url,
            )
            from castlearq_desktop.core.openvino_service import OpenVINOService
            from castlearq_desktop.ui.openvino_view import OpenVINOView
        except ImportError:
            self._openvino_service = None
            self._openvino_view = QLabel('Intel / OpenVINO no disponible.')
            return self._openvino_view
        else:
            client = CoreOpenVINOClient(default_openvino_base_url())
            self._openvino_service = OpenVINOService(client, parent=self)
            self._openvino_service.busy_changed.connect(self._resume_close_after_openvino)
            self._openvino_view = OpenVINOView(
                service=self._openvino_service, private=self._private_core_version is not None,
                private_inference=self._private_openvino, parent=self,
            )
            self._openvino_view.set_inference_supported(False)
            self._openvino_view.library_requested.connect(lambda: self._sidebar.setCurrentRow(LIBRARY))
            return self._openvino_view

    def _on_sidebar_page_changed(self, index: int) -> None:
        self._workspace.set_route(index)
        if index in (HUB, DOWNLOADS) and self._model_hub is not None:
            self._model_hub.show_downloads(index == DOWNLOADS)
        self._stacked.setCurrentIndex(HUB if index == DOWNLOADS else index)
        if index == HOME:
            history = getattr(self._chat_view, "history_panel", None)
            if history is not None:
                history.read_recent(self._home.set_recent)
        if self._model_hub is not None and not self._core_is_ready():
            return
        if index == LIBRARY:
            if self._model_hub is not None:
                self._refresh_hub_library()
                return
            # Local library: query Core's artifacts with full identity.
            service = getattr(self, "_artifact_library_service", None)
            if service is not None:
                service.refresh()
            cli = getattr(self, "_local_library_service", None)
            if cli is not None:
                self._schedule_library_refresh(cli)
        elif index == OPENVINO:
            view = getattr(self, "_openvino_view", None)
            if not self._http_artifacts_ready and view is not None and hasattr(view, "set_loading"):
                view.set_loading()
            service = getattr(self, "_artifact_library_service", None)
            if service is not None:
                service.refresh()
            cli = getattr(self, "_local_library_service", None)
            if cli is not None:
                self._schedule_library_refresh(cli)

    def _resume_close_after_run(self, busy: bool = False) -> None:
        if self._waiting_for_gguf_close and not busy:
            QTimer.singleShot(0, self._continue_gguf_close)

    def _continue_gguf_close(self) -> None:
        if self._waiting_for_gguf_close:
            self._waiting_for_gguf_close = False
            self.close()

    def _on_chat_close_failed(self, message: str) -> None:
        if self._waiting_for_gguf_close:
            self._waiting_for_gguf_close = False
            self.setEnabled(True)
            self.statusBar().showMessage(message)

    def _resume_close_after_history(self) -> None:
        if self._waiting_for_history:
            self._waiting_for_history = False
            QTimer.singleShot(0, self.close)

    def _resume_close_after_openvino(self, busy: bool) -> None:
        if not busy and self._waiting_for_openvino:
            self._waiting_for_openvino = False
            QTimer.singleShot(0, self.close)

    def closeEvent(self, event: object) -> None:
        """Route window close through the controller; defer while shutting down.

        When a controller is present and shutdown has not yet reached a terminal
        outcome, the close is deferred (event ignored) so the Qt event loop stays
        alive while the controller coordinates a non-blocking shutdown. The
        application exits only after the controller emits its terminal outcome.
        """
        if self._private_openvino and self._openvino_service is not None and self._openvino_service.is_busy:
            self._waiting_for_openvino = True
            self.statusBar().showMessage("Esperando que Core termine la inferencia OpenVINO…")
            self.setEnabled(False)
            event.ignore()
            return
        if self._import_process is not None:
            self._close_after_import = True
            self.statusBar().showMessage("Terminando el registro del archivo GGUF…")
            self.setEnabled(False)
            event.ignore()
            return
        chat_service = getattr(self, "_chat_service", None)
        independent_run = getattr(chat_service, "is_running_gguf", False)
        observed_chat = getattr(chat_service, "has_observed_chat", False)
        openvino_chat = getattr(chat_service, "has_openvino_chat", False)
        # Keep Core and its authenticated transport alive through the DELETE
        # response. Also drain a pending open and any cleanup of a stale open.
        if chat_service is not None and (
            independent_run or observed_chat or openvino_chat or chat_service.has_session
            or chat_service.is_busy or chat_service.session_work_pending
        ):
            self._waiting_for_gguf_close = True
            if independent_run:
                chat_service.invalidate()
            elif chat_service.can_cancel_turn:
                chat_service.cancel_turn()
            elif not chat_service.is_busy and chat_service.has_session:
                chat_service.close_session(confirm=True)
            self.statusBar().showMessage(
                "Cerrando la sesión OpenVINO…" if openvino_chat else "Cerrando la operación GGUF…"
            )
            self.setEnabled(False)
            event.ignore()
            return
        history = getattr(getattr(self, "_chat_view", None), "history_panel", None)
        if history is not None and history.pending:
            self._waiting_for_history = True
            self.statusBar().showMessage("Terminando las operaciones del historial…")
            self.setEnabled(False)
            event.ignore()
            return
        if history is not None and history.has_unsaved and not self._accepted_unsaved_history:
            self.setEnabled(True)
            answer = QMessageBox.question(
                self, "Historial sin guardar",
                "Hay turnos que siguen sin guardarse. ¿Cerrar Desktop de todos modos?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self._accepted_unsaved_history = True
        self._store_probe.cancel()
        self._invalidate_core_capabilities(clear_chat_session=True)
        controller = self._controller
        updater = getattr(self, "_update_controller", None)
        if updater is not None:
            try:
                updater.invalidate()
            except Exception:  # noqa: BLE001 - close must not fail
                pass
        catalog_ctl = getattr(self, "_catalog_controller", None)
        if catalog_ctl is not None:
            try:
                catalog_ctl.invalidate()
            except Exception:  # noqa: BLE001 - close must not fail
                pass
        explorer = getattr(self, "_model_explorer", None)
        if explorer is not None and hasattr(explorer, "invalidate"):
            try:
                explorer.invalidate()
            except Exception:  # noqa: BLE001 - close must not fail
                pass
        library = getattr(self, "_local_library", None)
        if library is not None and hasattr(library, "invalidate"):
            try:
                library.invalidate()
            except Exception:  # noqa: BLE001 - close must not fail
                pass
        library_service = getattr(self, "_local_library_service", None)
        if library_service is not None:
            try:
                library_service.close()
            except Exception:  # noqa: BLE001 - close must not fail
                pass
        artifact_service = getattr(self, "_artifact_library_service", None)
        if artifact_service is not None:
            artifact_service.close()
        chat_service = getattr(self, "_chat_service", None)
        if chat_service is not None:
            # All session operations have drained before the controller stops.
            chat_service.close()
        if controller is not None and not controller.shutdown_complete:
            controller.request_shutdown()
            event.ignore()
        else:
            event.accept()
