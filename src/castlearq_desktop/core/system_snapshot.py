# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Bounded, read-only probes of the verified Core interpreter."""
import json

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from castlearq_desktop.core.download_service import parse_store_payload


def _payload(raw, command, *, exit_codes=(0,)):
    document = json.loads(raw)
    if (not isinstance(document, dict) or document.get("schema") != "castlearq.cli"
            or document.get("command") != command or document.get("exit_code") not in exit_codes
            or not isinstance(document.get("payload"), dict)):
        raise ValueError("Invalid Core CLI envelope")
    return document["payload"]


def parse_detection(raw):
    payload = _payload(raw, "detect")
    if (not all(isinstance(payload.get(key), dict) for key in ("cpu", "memory"))
            or not all(isinstance(payload.get(key), list) for key in ("gpus", "runtimes"))
            or ("system" in payload and not isinstance(payload["system"], dict))):
        raise ValueError("Invalid Core detection payload")
    return payload


def parse_runtime(raw):
    payload = _payload(raw, "runtime", exit_codes=(0, 1))
    if not all(isinstance(payload.get(key), dict) for key in ("runtime", "capability")):
        raise ValueError("Invalid Core runtime payload")
    return payload


def parse_openvino(raw):
    payload = json.loads(raw)
    if (not isinstance(payload, dict)
            or not all(type(payload.get(key)) is bool
                       for key in ("installed", "available", "genai_available", "genai_installed"))
            or not isinstance(payload.get("supported_devices"), list)
            or not all(isinstance(device, str) for device in payload["supported_devices"])):
        raise ValueError("Invalid OpenVINO runtime probe")
    return payload


# Core's CLI runtime projection omits the devices already observed by its
# resolver. Reuse both in the sealed interpreter, so detection runs only once.
_RUNTIME = """
from dataclasses import asdict
import json
from castlearq.main import _json_runtime_payload
from castlearq.runtimes import resolve_llama_runtime

resolved = resolve_llama_runtime()
report = _json_runtime_payload(resolved)
if resolved.capability is not None:
    report["devices"] = [asdict(device) for device in resolved.capability.devices]
    report["device_enumeration_status"] = resolved.capability.device_enumeration_status
print(json.dumps({"schema": "castlearq.cli", "command": "runtime",
                  "exit_code": 0 if resolved.identity.availability.value == "available" else 1,
                  "payload": report}))
"""

# Same runtime-only discovery that the sealed candidate uses for /v1/artifacts.
# It enumerates devices without reading, compiling, or loading an IR.
_OPENVINO = """
from dataclasses import asdict
from importlib.util import find_spec
import json
from castlearq.openvino_compatibility import _detect_openvino_runtime
report = asdict(_detect_openvino_runtime())
report.update(installed=find_spec("openvino") is not None,
              genai_installed=find_spec("openvino_genai") is not None)
print(json.dumps(report))
"""

_PROBES = {
    "detect": (["-m", "castlearq.main", "detect", "--json"], parse_detection),
    "runtime": (["-c", _RUNTIME], parse_runtime),
    "openvino": (["-c", _OPENVINO], parse_openvino),
    "store": (["-m", "castlearq.main", "store", "--json"],
              lambda raw: parse_store_payload(raw.decode("utf-8"))[0]),
}


class SystemSnapshot(QObject):
    finished = Signal(object)

    def __init__(self, parent=None, *, command="detect"):
        super().__init__(parent)
        self._args, self._parse = _PROBES[command]
        self._process = None

    def refresh(self, interpreter):
        self.cancel()
        process = QProcess(self)
        self._process = process
        process.setStandardErrorFile(QProcess.nullDevice())
        timer = QTimer(process, singleShot=True, interval=8_000)

        def complete(ok):
            timer.stop()
            if process is not self._process:
                process.deleteLater()
                return
            self._process = None
            data = None
            if ok:
                try:
                    data = self._parse(bytes(process.readAllStandardOutput()))
                except (ValueError, RecursionError):
                    pass
            self.finished.emit(data)
            process.deleteLater()

        def expire():
            if process is self._process:
                self.cancel()
                self.finished.emit(None)

        process.finished.connect(lambda code, status: complete(code == 0 and status == QProcess.NormalExit))
        process.errorOccurred.connect(
            lambda error: complete(False) if error == QProcess.FailedToStart else None
        )
        timer.timeout.connect(expire)
        timer.start()
        process.start(interpreter, ["-I", "-B", *self._args])

    def cancel(self):
        process, self._process = self._process, None
        if process is not None:
            process.kill()
