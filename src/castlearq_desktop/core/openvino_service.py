from __future__ import annotations
from typing import Optional
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from castlearq_desktop.core.openvino_client import CoreOpenVINOClient, OpenVINOClientError, OpenVINOInferResult


class _OVBridge(QObject):
    finished = Signal(object, object)

    def deliver(self, result, error):
        self.finished.emit(result, error)


class OpenVINOService(QObject):
    completed = Signal(str, str)
    failed = Signal(str)
    busy_changed = Signal(bool)

    def __init__(self, client: CoreOpenVINOClient, parent=None):
        super().__init__(parent)
        self._client = client
        self._busy = False
        self._last_result = None

    @property
    def last_result(self):
        return self._last_result

    @property
    def is_busy(self):
        return self._busy

    def infer(self, model_id, prompt, device="CPU", max_tokens=8, artifact_id=None, content_id=None):
        if self._busy:
            self.failed.emit("OpenVINO ocupado.")
            return
        self._busy = True
        self.busy_changed.emit(True)
        bridge = _OVBridge(self)
        bridge.finished.connect(self._on_finished)
        runnable = _OVRunnable(
            bridge,
            self._client,
            model_id,
            prompt,
            device,
            max_tokens,
            artifact_id=artifact_id,
            content_id=content_id,
        )
        QThreadPool.globalInstance().start(runnable)

    def _on_finished(self, result, error):
        self._busy = False
        self.busy_changed.emit(False)
        if error is not None:
            self.failed.emit(str(error))
        else:
            self._last_result = result
            self.completed.emit(result.text, result.effective_device)


class _OVRunnable(QRunnable):
    def __init__(self, bridge, client, model_id, prompt, device, max_tokens, artifact_id=None, content_id=None):
        super().__init__()
        self._bridge = bridge
        self._client = client
        self._model_id = model_id
        self._prompt = prompt
        self._device = device
        self._max_tokens = max_tokens
        self._artifact_id = artifact_id
        self._content_id = content_id
        self.setAutoDelete(True)

    def run(self):
        try:
            infer_kwargs: dict[str, Any] = {
                "device": self._device,
                "max_tokens": self._max_tokens,
            }
            if self._artifact_id:
                infer_kwargs["artifact_id"] = self._artifact_id
            if self._content_id:
                infer_kwargs["content_id"] = self._content_id
            res = self._client.infer(
                self._model_id,
                self._prompt,
                **infer_kwargs,
            )
        except OpenVINOClientError as exc:
            self._bridge.deliver(None, exc.user_message)
            return
        except Exception as exc:  # pragma: no cover - defensive
            self._bridge.deliver(None, str(exc))
            return
        self._bridge.deliver(res, None)
