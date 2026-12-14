from __future__ import annotations
from typing import Optional
from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QLineEdit, QScrollArea, QSpinBox, QTextEdit
from castlearq_desktop.core.execution_info import GenerationMetrics
from castlearq_desktop.core.openvino_client import VALID_DEVICES
from castlearq_desktop.core.openvino_service import OpenVINOService
from castlearq_desktop.core.think_parser import split_think_output
from castlearq_desktop.ui.chat_metrics import format_generation_metrics
from castlearq_desktop.ui.styles import action_button, set_tone, text_label
from castlearq_desktop.ui.system_pages import field, form, openvino_detail, runtime_state, scroll_layout, section


_EMPTY_MODELS_TEXT = "Sin modelos OpenVINO disponibles"
_DEFAULT_MAX_TOKENS = 1024
_MIN_MAX_TOKENS = 1
_MAX_MAX_TOKENS = 2048


class OpenVINOView(QScrollArea):
    library_requested = Signal()

    def __init__(self, service: OpenVINOService, parent=None, *, private=False, private_inference=False):
        super().__init__(parent)
        self._service = service
        self._private = private
        self._private_inference = private_inference
        self._has_runtime_evidence = False
        self._service.completed.connect(self._on_completed)
        self._service.failed.connect(self._on_failed)
        self._service.busy_changed.connect(self._on_busy)
        self._raw_output = ""
        self._history: list[tuple[str, str]] = []
        self._history_model: Optional[str] = None
        self._max_history_turns = 10
        self._pending_user_text: Optional[str] = None
        self._pending_model_id: Optional[str] = None
        self._pending_model_format: Optional[str] = None
        self._pending_model_artifact_id: Optional[str] = None
        self._pending_model_content_id: Optional[str] = None
        self._model_formats: dict[str, str] = {}
        self._ambiguous_model_ids: set[str] = set()
        self._inference_supported = False
        self._selected_format: Optional[str] = None
        self._models_loading = False
        self._models_error: Optional[str] = None
        self._think_timer = QTimer(self)
        self._think_timer.setInterval(400)
        self._think_timer.timeout.connect(self._tick_think)
        self._think_dots = 0
        outer = scroll_layout(self)
        runtime, layout = section("Estado del runtime", "bolt")
        self._runtime_state = text_label(role="badge")
        layout.addWidget(self._runtime_state, 0, Qt.AlignmentFlag.AlignLeft)
        self._runtime_note = text_label(role="muted", wrap=True)
        layout.addWidget(self._runtime_note)
        outer.addWidget(runtime)

        devices, layout = section("Dispositivos reconocidos por OpenVINO", "gpu")
        self._runtime_devices = text_label(role="muted", wrap=True)
        layout.addWidget(self._runtime_devices)
        outer.addWidget(devices)

        box, layout = section("Inferencia con modelos IR", "cpu")
        self._admission = text_label(role="caption", wrap=True)
        layout.addWidget(self._admission)
        self._model = QComboBox(box)
        self._model.setPlaceholderText("Selecciona un modelo OpenVINO")
        self._model.setAccessibleName("Modelo OpenVINO IR registrado")
        self._model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        layout.addWidget(self._model)
        self._model_status = text_label(role="caption", wrap=True)
        layout.addWidget(self._model_status)
        self._library = action_button("Ver Biblioteca", "link")
        self._library.clicked.connect(self.library_requested.emit)
        layout.addWidget(self._library, 0, Qt.AlignmentFlag.AlignLeft)

        row = QHBoxLayout()
        self._device = QComboBox(box)
        self._device.setPlaceholderText("Sin dispositivo admitido")
        self._device.setAccessibleName("Dispositivo solicitado")
        if not private:
            self._device.addItems(VALID_DEVICES)
            self._device.setCurrentIndex(0)
        row.addWidget(text_label("Dispositivo", "muted"))
        row.addWidget(self._device, 1)
        layout.addLayout(row)
        tokens = QHBoxLayout()
        self._max_tokens_label = text_label("Máximo de tokens", "muted")
        tokens.addWidget(self._max_tokens_label)
        self._max_tokens = QSpinBox(box)
        self._max_tokens.setRange(_MIN_MAX_TOKENS, _MAX_MAX_TOKENS)
        self._max_tokens.setValue(_DEFAULT_MAX_TOKENS)
        self._max_tokens.setAccessibleName("Máximo de tokens")
        self._max_tokens.setToolTip("Máximo de nuevos tokens a generar (1-2048).")
        tokens.addWidget(self._max_tokens)
        tokens.addStretch()
        layout.addLayout(tokens)
        self._device_status = text_label(role="caption", wrap=True)
        layout.addWidget(self._device_status)
        self._model.currentIndexChanged.connect(self._on_model_changed)
        self._device.currentIndexChanged.connect(self._update_controls)

        self._status = text_label(role="caption", wrap=True)
        layout.addWidget(self._status)
        layout.addStretch()
        self._work = QGridLayout()
        self._work.setSpacing(12)
        outer.addLayout(self._work)
        self._form_panel = box
        response, layout = section("Entrada y respuesta", "chat")
        self._response_panel = response
        self._prompt = QLineEdit(response)
        self._prompt.setPlaceholderText("Escribe una instrucción")
        self._prompt.setAccessibleName("Texto de entrada")
        layout.addWidget(self._prompt)
        self._run = action_button("Ejecutar", "primary")
        self._run.clicked.connect(self._on_run)
        layout.addWidget(self._run, 0, Qt.AlignmentFlag.AlignLeft)
        self._think_indicator = text_label("Procesando", "caption")
        self._think_indicator.setObjectName("thinkIndicator")
        self._think_indicator.hide()
        layout.addWidget(self._think_indicator)
        self._output = QTextEdit(response)
        self._output.setReadOnly(True)
        self._output.setAccessibleName("Respuesta de OpenVINO")
        self._output.setPlaceholderText("La respuesta aparecerá aquí tras una ejecución.")
        self._output.setMinimumHeight(86)
        self._output.setMaximumHeight(160)
        layout.addWidget(self._output)
        self._reasoning_toggle = action_button("Ver salida de razonamiento")
        self._reasoning_toggle.setCheckable(True)
        self._reasoning_toggle.hide()
        self._reasoning_toggle.toggled.connect(self._on_reasoning_toggled)
        layout.addWidget(self._reasoning_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self._reasoning_output = QTextEdit(response)
        self._reasoning_output.setReadOnly(True)
        self._reasoning_output.hide()
        layout.addWidget(self._reasoning_output)


        metrics, layout = section("Resultado de la ejecución", "activity")
        fields = form(layout)
        self._effective_device = field(fields, "Dispositivo efectivo", "Sin ejecución")
        self._finish_reason = field(fields, "Motivo de finalización", "Sin ejecución")
        self._metrics = text_label("Sin métricas de ejecución.", "caption", wrap=True)
        layout.addWidget(self._metrics)
        outer.addWidget(metrics)
        outer.addStretch()
        self._compact = None
        self._arrange_work()
        self.set_runtime_report()
        self._update_admission()
        self.set_models([])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange_work()

    def _arrange_work(self):
        compact = self.viewport().width() < 730
        if self._compact == compact:
            return
        self._compact = compact
        for panel in (self._form_panel, self._response_panel):
            self._work.removeWidget(panel)
        self._work.addWidget(self._form_panel, 0, 0)
        self._work.addWidget(self._response_panel, int(compact), int(not compact))
        self._work.setColumnStretch(0, 2 if compact else 1)
        self._work.setColumnStretch(1, 0 if compact else 2)

    def reset_conversation(self) -> None:
        self._history = []
        self._pending_user_text = None

    def _build_prompt(self, model_id: str, current: str) -> str:
        if self._history_model != model_id:
            self._history = []
            self._history_model = model_id
        blocks = []
        for user_text, assistant_text in self._history[-self._max_history_turns:]:
            blocks.append(f"<|im_start|>user\n{user_text}<|im_end|>\n")
            blocks.append(f"<|im_start|>assistant\n{assistant_text}<|im_end|>\n")
        blocks.append(f"<|im_start|>user\n{current}<|im_end|>\n")
        blocks.append("<|im_start|>assistant\n")
        return "".join(blocks)

    def _on_run(self):
        model_id = self._model.currentText().strip()
        current = self._prompt.text()
        if not model_id or model_id == _EMPTY_MODELS_TEXT:
            self._status.setText("Selecciona un modelo IR (model_id obligatorio).")
            return
        if not current.strip():
            self._status.setText("Escribe un texto de entrada.")
            return
        if not self._inference_supported or not self._device.currentText():
            self._status.setText(self._admission.text())
            return
        if model_id in self._ambiguous_model_ids:
            self._status.setText(
                "Core no permite identificar inequívocamente el archivo seleccionado: "
                "hay varios artefactos con este model_id."
            )
            return
        max_tokens = self._max_tokens.value()
        if not (_MIN_MAX_TOKENS <= max_tokens <= _MAX_MAX_TOKENS):
            self._status.setText(f"max_tokens debe estar entre {_MIN_MAX_TOKENS} y {_MAX_MAX_TOKENS}.")
            return
        fmt = self._model_formats.get(model_id)
        if fmt is None and self._pending_model_id == model_id:
            fmt = self._pending_model_format or self._selected_format
        if fmt != "OpenVINO IR":
            self._status.setText(
                f"El artefacto '{model_id}' no tiene un formato OpenVINO IR admitido "
                f"(formato actual: {fmt or 'desconocido'})."
            )
            return
        artifact_id, content_id = self._selected_artifact_selector()
        if self._private and not (artifact_id and content_id):
            self._status.setText("Core no ha verificado la identidad exacta del artefacto OpenVINO.")
            return
        self._status.setText("Ejecutando inferencia OpenVINO…")
        self._effective_device.setText("Sin verificar")
        self._finish_reason.setText("Sin verificar")
        self._metrics.setText("Sin métricas de ejecución.")
        prompt = self._build_prompt(model_id, current)
        self._pending_user_text = current
        self._service.infer(
            model_id,
            prompt,
            device=self._device.currentText(),
            max_tokens=max_tokens,
            artifact_id=artifact_id,
            content_id=content_id,
        )

    def _on_completed(self, text, dev):
        self._stop_think()
        self._think_indicator.setVisible(False)
        split = split_think_output(text)
        self._raw_output = split.raw_output
        has_unclosed_or_malformed_think = ("<think>" in split.final_text) or ("</think>" in split.final_text)

        result = getattr(self._service, "last_result", None)
        finish_reason = getattr(result, "finish_reason", None) if result is not None else None

        # Salida incompleta o malformada:
        # 1) Bloque think no cerrado o malformado (independientemente de finish_reason)
        # 2) finish_reason == "length" sin una respuesta final válida
        normalized_finish_reason = (
            finish_reason.strip().casefold()
            if isinstance(finish_reason, str)
            else ""
        )
        is_incomplete = has_unclosed_or_malformed_think or (
            normalized_finish_reason == "length" and not split.final_text.strip()
        )

        if is_incomplete:
            notice = "⚠️ La salida parece incompleta o malformada; no se mostrará como respuesta final."
            self._output.setPlainText(notice)
            # Preservar el razonamiento para inspección en la sección colapsable
            incomplete_reasoning = split.raw_output.replace("<think>", "").replace("</think>", "").strip()
            if incomplete_reasoning:
                self._reasoning_toggle.setVisible(True)
                self._reasoning_toggle.setChecked(False)
                self._reasoning_output.setPlainText(incomplete_reasoning)
                self._reasoning_output.setVisible(False)
            else:
                self._reasoning_toggle.setVisible(False)
                self._reasoning_output.setVisible(False)
                self._reasoning_output.clear()
        else:
            self._output.setPlainText(split.final_text)
            if split.has_reasoning:
                self._reasoning_toggle.setVisible(True)
                self._reasoning_toggle.setChecked(False)
                self._reasoning_output.setPlainText(split.reasoning_text)
                self._reasoning_output.setVisible(False)
            else:
                self._reasoning_toggle.setVisible(False)
                self._reasoning_output.setVisible(False)
                self._reasoning_output.clear()

        if self._pending_user_text is not None:
            if not is_incomplete and split.final_text.strip():
                self._history.append((self._pending_user_text, split.final_text))
            self._pending_user_text = None

        device_text = "No verificado" if dev == "unverified" else str(dev)
        reason_text = {"length": "Límite de tokens", "stop": "Fin de la respuesta"}.get(
            normalized_finish_reason, finish_reason if isinstance(finish_reason, str) and finish_reason else "Sin verificar"
        )
        metrics = getattr(result, "metrics", None)
        if isinstance(metrics, GenerationMetrics):
            self._metrics.setText(format_generation_metrics(metrics))
        self._effective_device.setText(device_text)
        self._finish_reason.setText(reason_text)
        raw_reason = finish_reason if isinstance(finish_reason, str) and finish_reason else "no disponible"
        status = f"Completado. Motivo de finalización: {raw_reason}. Dispositivo: {device_text}"
        self._status.setText(status)

    def _on_failed(self, msg):
        self._stop_think()
        self._think_indicator.setVisible(False)
        self._status.setText(msg)
        self._pending_user_text = None

    def _on_busy(self, busy):
        self._run.setEnabled(not busy)
        if busy:
            self._status.setText("Ejecutando inferencia OpenVINO…")
            self._think_dots = 0
            self._think_indicator.setVisible(True)
            self._think_timer.start()
        else:
            self._stop_think()
            self._think_indicator.setVisible(False)
        self._update_controls()

    def _tick_think(self):
        self._think_dots = (self._think_dots + 1) % 4
        dots = "." * self._think_dots
        self._think_indicator.setText(f"Procesando{dots}")

    def _stop_think(self):
        if self._think_timer.isActive():
            self._think_timer.stop()

    def _on_reasoning_toggled(self, checked):
        self._reasoning_output.setVisible(checked)

    def _update_controls(self):
        model_text = self._model.currentText().strip()
        device_text = self._device.currentText().strip()
        self._device_status.setText(
            f"Dispositivo solicitado: {device_text}" if device_text else
            "Core todavía no ha confirmado un dispositivo admitido para esta operación."
        )
        if self._private:
            enabled = self._inference_supported and not self._service.is_busy
            self._device.setEnabled(enabled and self._device.count() > 0)
            self._model.setEnabled(enabled)
            self._max_tokens.setEnabled(enabled)
            self._prompt.setEnabled(enabled)
        else:
            self._device.setEnabled(self._inference_supported and self._device.count() > 0)
        self._library.setVisible(not model_text and not self._models_loading)
        if self._models_loading:
            self._model_status.setText("Cargando artefactos OpenVINO locales…")
            self._run.setEnabled(False)
            return
        if self._models_error is not None:
            self._model_status.setText("No se pudo cargar la biblioteca local.")
            self._run.setEnabled(False)
            return
        if not model_text or model_text == _EMPTY_MODELS_TEXT:
            self._model_status.setText(
                "El selector está vacío."
            )
            self._run.setEnabled(False)
            return
        if self._pending_model_id == model_text:
            self._model_status.setText(f"Modelo pendiente: {model_text}")
        else:
            self._model_status.setText(f"Modelo seleccionado: {model_text}")
        self._run.setEnabled(
            self._inference_supported and bool(device_text) and model_text not in self._ambiguous_model_ids
            and self._model_formats.get(model_text) == "OpenVINO IR" and not self._service.is_busy
            and (not self._private or all(self._selected_artifact_selector()))
        )

    def _on_model_changed(self):
        model_id = self._model.currentText().strip()
        if model_id and model_id != _EMPTY_MODELS_TEXT:
            if model_id == self._pending_model_id:
                self._selected_format = (
                    self._pending_model_format
                    or self._model_formats.get(model_id)
                )
            else:
                self._selected_format = self._model_formats.get(model_id)
        self._update_controls()

    def set_loading(self) -> None:
        self._models_loading = True
        self._models_error = None
        self._status.setText("Cargando artefactos OpenVINO de la biblioteca local…")
        self._update_controls()

    def set_load_error(self, message: str) -> None:
        self.set_models([], error=message)

    def set_selected_model(
        self,
        model_id: str,
        format: Optional[str] = None,
        artifact_id: Optional[str] = None,
        content_id: Optional[str] = None,
    ) -> None:
        model_id = (model_id or "").strip()
        if not model_id:
            self._status.setText("Modelo OpenVINO no disponible.")
            return
        self._pending_model_id = model_id
        self._pending_model_format = format
        self._pending_model_artifact_id = artifact_id
        self._pending_model_content_id = content_id
        self._selected_format = format
        idx = self._model.findText(model_id)
        if idx >= 0:
            self._model.setCurrentIndex(idx)
            self._selected_format = format or self._model_formats.get(model_id)
            self._status.setText(f"Modelo seleccionado: {model_id}")
        else:
            self._status.setText(f"Modelo no disponible en OpenVINO: {model_id}")
        self._update_controls()

    def get_selected_format(self) -> Optional[str]:
        """Return the format of the currently selected model, if known."""
        return self._selected_format

    def _selected_artifact_selector(
        self,
    ) -> tuple[Optional[str], Optional[str]]:
        """Return the (artifact_id, content_id) of the selected OpenVINO model.

        Core resolves the executable artifact from these selectors. When
        several OpenVINO artifacts share the selected model_id, no selector is
        returned: the user must disambiguate explicitly instead of Desktop
        picking one silently.
        """
        model_id = self._model.currentText().strip()
        infos = self._model_artifacts.get(model_id)
        if not infos:
            return None, None
        if len(infos) == 1:
            return infos[0].get("artifact_id"), infos[0].get("content_id")
        # Ambiguous among OpenVINO artifacts: do not guess. Execution of an
        # ambiguous model is already blocked in _on_run.
        return None, None

    def set_runtime_report(self, report=None, *, loading=False, failed=False):
        self._has_runtime_evidence |= report is not None or loading or failed
        if (not self._private or self._private_inference) and self._has_runtime_evidence:
            verified = report["supported_devices"] if report and report.get("available") and report.get("genai_available") else ()
            selected = self._device.currentText()
            with QSignalBlocker(self._device):
                self._device.clear()
                self._device.addItems([device for device in VALID_DEVICES if device in verified])
                if selected in verified:
                    self._device.setCurrentText(selected)
                elif self._device.count():
                    self._device.setCurrentIndex(0)
            self._update_controls()
        if report is None:
            self._runtime_state.setText("Consultando…" if loading else "Sin verificar")
            set_tone(self._runtime_state, "error" if failed else "neutral")
            self._runtime_note.setText(
                "Falló la consulta de OpenVINO." if failed else "Core aún no ha informado el estado del runtime."
            )
            self._runtime_devices.setText("Sin información de dispositivos del runtime.")
            return
        state, tone = runtime_state(report)
        self._runtime_state.setText(state)
        set_tone(self._runtime_state, tone)
        detail = openvino_detail(report)
        if report.get("genai_installed") is False:
            detail += " La dependencia openvino_genai tampoco está instalada." if not report["installed"] else (
                " La dependencia openvino_genai está ausente."
            )
        elif report.get("genai_available"):
            detail += f" · GenAI {report.get('genai_version') or 'disponible'}"
        self._runtime_note.setText(detail)
        devices = report["supported_devices"]
        self._runtime_devices.setText(
            " · ".join(devices) if devices else "OpenVINO no detectó dispositivos."
            if report.get("device_enumeration_status") == "no_devices" else
            "Core no pudo verificar los dispositivos de OpenVINO."
        )

    def _update_admission(self):
        if self._private and not self._private_inference:
            detail = "La ejecución integrada de OpenVINO no está acreditada para este candidato privado."
        elif not self._inference_supported:
            detail = "La inferencia OpenVINO no está disponible para la versión de Core confirmada."
        else:
            detail = "Core evalúa el artefacto y el dispositivo al ejecutar."
        self._admission.setText(detail)
        set_tone(self._admission, "neutral" if self._inference_supported else "warning")

    def set_inference_supported(self, supported: bool) -> None:
        """Set the version-gated integrated inference capability."""
        self._inference_supported = supported is True and (not self._private or self._private_inference)
        self._update_admission()
        self._update_controls()

    def set_models(
        self,
        model_ids,
        formats=None,
        *,
        error=None,
        ambiguous_model_ids=(),
        artifacts=None,
    ):
        previous_model_id = self._model.currentText().strip()
        self._model_formats = dict(formats or {})
        self._ambiguous_model_ids = set(ambiguous_model_ids or ())
        # Identity of each OpenVINO artifact Core reported, keyed by model_id.
        # Several artifacts may share one model_id; they are distinguished by
        # artifact_id/content_id and never collapsed into a single entry.
        self._model_artifacts: dict[str, list[dict[str, Optional[str]]]] = {}
        if artifacts is not None:
            for art in artifacts:
                mid = (
                    getattr(art, "model_id", None)
                    if not isinstance(art, dict)
                    else art.get("model_id")
                )
                if not mid:
                    continue
                self._model_artifacts.setdefault(mid, []).append(
                    {
                        "artifact_id": (
                            getattr(art, "artifact_id", None)
                            if not isinstance(art, dict)
                            else art.get("artifact_id")
                        ),
                        "content_id": (
                            getattr(art, "content_id", None)
                            if not isinstance(art, dict)
                            else art.get("content_id")
                        ),
                        "format": (
                            getattr(art, "format", None)
                            if not isinstance(art, dict)
                            else art.get("format")
                        ),
                        "backend": (
                            getattr(art, "backend", None)
                            if not isinstance(art, dict)
                            else art.get("backend")
                        ),
                    }
                )
        self._models_loading = False
        self._models_error = error
        self._model.clear()
        ids = [str(mid) for mid in (model_ids or []) if str(mid).strip()]
        if error is not None:
            self._model.addItem("Error al cargar modelos OpenVINO")
            item = self._model.model().item(0)
            if item is not None:
                item.setEnabled(False)
            self._model.setCurrentIndex(-1)
            self._status.setText(
                f"No se pudo cargar la biblioteca local: {error}"
            )
            self._update_controls()
            return
        if not ids:
            self._model.addItem(_EMPTY_MODELS_TEXT)
            item = self._model.model().item(0)
            if item is not None:
                item.setEnabled(False)
            self._model.setCurrentIndex(-1)
            if self._pending_model_id is not None:
                self._status.setText(
                    f"No se encontró '{self._pending_model_id}' entre los "
                    "artefactos OpenVINO locales."
                )
            else:
                self._status.setText(
                    "No hay artefactos OpenVINO locales de formato IR."
                )
            self._update_controls()
            return
        for mid in ids:
            self._model.addItem(mid)
        if self._pending_model_id in ids:
            selected_model_id = self._pending_model_id
            self._model.setCurrentIndex(ids.index(selected_model_id))
            self._selected_format = (
                self._model_formats.get(selected_model_id)
                or self._pending_model_format
            )
            self._pending_model_id = None
            self._pending_model_format = None
            self._status.setText(f"Modelo seleccionado: {selected_model_id}")
        else:
            selected_model_id = (
                previous_model_id if previous_model_id in ids else ids[0]
            )
            self._model.setCurrentIndex(ids.index(selected_model_id))
            if self._pending_model_id is not None:
                self._status.setText(
                    f"Modelo no disponible en OpenVINO: {self._pending_model_id}"
                )
            else:
                self._status.setText(f"Modelo seleccionado: {selected_model_id}")
        self._update_controls()
