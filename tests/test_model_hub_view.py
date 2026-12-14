"""Model Hub contract, interaction and lifecycle tests."""
import hashlib
import json

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox

from castlearq_desktop.core.artifacts_client import parse_artifacts_response
from castlearq_desktop.core.model_hub_client import HUB, OPERATIONS, Selection
from castlearq_desktop.core.private_core import verify_candidate
from castlearq_desktop.core.download_service import is_chat_compatible_artifact
from castlearq_desktop.ui.main_window import MainWindow
from castlearq_desktop.ui.model_hub_view import ModelHubView


REPO = "owner/fixture"
COMMIT = "a" * 40
FIRST = "fixture-Q4_K_M-00001-of-00002.gguf"
SECOND = "fixture-Q4_K_M-00002-of-00002.gguf"
SINGLE = "fixture-Q8_0.gguf"
OP_ID = "a" * 32
NEXT_ID = "b" * 32


def artifact(name, quant="Q4_K_M"):
    return {"repository": REPO, "revision": {"status": "known", "value": COMMIT},
            "filename": name, "format": "GGUF", "quantization": {"value": quant},
            "declared_size": {"value": 512}, "declared_sha256": {"value": "c" * 64}}


def preview(name=FIRST):
    return {"selection": artifact(name), "plan": {
        "status": "ready", "required_disk_bytes": 1024,
        "remaining_disk_bytes": 512, "available_disk_bytes": 4096,
    }}


class DeferredClient:
    def __init__(self):
        self.requests = []
        self.aborted = False

    def request(self, method, path, callback, **details):
        self.requests.append((method, path, callback, details))

    def take(self, method, path):
        actual, actual_path, callback, details = self.requests.pop(0)
        assert (actual, actual_path) == (method, path)
        return callback, details

    def answer(self, method, path, status, body):
        callback, details = self.take(method, path)
        callback(status, body)
        return details

    def abort(self):
        self.aborted = True


@pytest.fixture
def hub(qtbot):
    client = DeferredClient()
    view = ModelHubView(client=client)
    qtbot.addWidget(view)
    view.show()
    view.set_ready(True)
    # Drive polls deterministically while preserving the timer and all handlers.
    view._timer.setInterval(60_000)
    return view, client


def search(view, client):
    view._input.setText("fixture")
    view._search.click()
    return client.answer("GET", HUB + "/search", 200, {
        "candidates": [{"repository": REPO}], "next_cursor": "jqyl",
    })


def select_split(view, client):
    search(view, client)
    view._results.setCurrentRow(0)
    first, second, single = artifact(FIRST), artifact(SECOND), artifact(SINGLE, "Q8_0")
    client.answer("GET", HUB + "/repository", 200, {
        "repository": REPO, "metadata": {"author": "owner", "license": {"value": "apache-2.0"}},
        "variants": [{"artifacts": [first, second, single]}],
        "split_sets": [{"entrypoint": FIRST, "size_bytes": 1024, "files": [first, second]}],
    })
    assert not view._plan_button.isEnabled()
    assert view._variant.rowCount() == 2
    view._variant.selectRow(0)
    assert FIRST in view._detail.toPlainText() and SECOND in view._detail.toPlainText()
    assert COMMIT in view._detail.toPlainText()
    assert "apache-2.0" in view._repository_meta.text()


def start(view, client, *, resume=False, identifier=OP_ID):
    (view._resume if resume else view._download).click()
    pin = Selection(REPO, FIRST, COMMIT).payload()
    assert client.answer("POST", HUB + "/plan", 200, preview())["payload"] == pin
    assert view._confirmation is not None
    assert not client.requests
    view._confirmation.button(QMessageBox.StandardButton.Yes).click()
    assert client.answer("POST", OPERATIONS, 202, operation(identifier, "running"))["payload"] == pin
    return client.take("GET", f"{OPERATIONS}/{identifier}")[0]


def operation(identifier, state, **extra):
    return {"operation_id": identifier, "status": state,
            "progress": {"phase": "transferring", "percent": 50, "transferred_bytes": 512,
                         "reused_bytes": 0, "total_bytes": 1024, "current_file": SECOND,
                         "completed_files": 1, "total_files": 2, "verification": "passed",
                         "registration": "pending", **extra}}


def test_search_pagination_errors_and_stale_responses(hub, qtbot):
    view, client = hub
    view._input.setText("primera + nueva")
    view._search.click()
    assert "Buscando" in view._search_state.text()
    stale, details = client.take("GET", HUB + "/search")
    assert details["query"]["query"] == "primera + nueva"
    # Event delivery continues while the network request remains pending.
    ticks = []
    QTimer.singleShot(0, lambda: ticks.append(True))
    qtbot.waitUntil(lambda: bool(ticks))
    assert search(view, client)["query"] == {"query": "fixture", "limit": 20}
    stale(200, {"candidates": [{"repository": "owner/stale"}]})
    assert view._results.count() == 1
    view._more.click()
    assert "Cargando" in view._search_state.text()
    assert client.answer("GET", HUB + "/search", 502, {"error": "Fallo de origen"})["query"]["cursor"] == "jqyl"
    assert view._search_state.text() == "Fallo de origen"
    assert view._more.isEnabled()
    view._more.click()
    client.answer("GET", HUB + "/search", 200, {"candidates": [
        {"repository": REPO}, {"repository": "owner/page2"},
    ]})
    assert view._results.count() == 2 and not view._more.isEnabled()
    view._input.setText("ninguno")
    view._search.click()
    client.answer("GET", HUB + "/search", 200, {"candidates": []})
    assert "No se encontraron" in view._search_state.text()


def test_plan_decline_stale_plan_and_blocked_plan(hub):
    view, client = hub
    select_split(view, client)
    view._plan_button.click()
    assert "Consultando" in view._detail.toPlainText()
    old, details = client.take("POST", HUB + "/plan")
    assert details["payload"] == Selection(REPO, FIRST, COMMIT).payload()
    view._variant.selectRow(1)
    old(200, preview())
    assert "Plan de Core" not in view._detail.toPlainText()
    view._download.click()
    assert client.answer("POST", HUB + "/plan", 200, preview(SINGLE))["payload"]["filename"] == SINGLE
    view._confirmation.button(QMessageBox.StandardButton.No).click()
    assert not client.requests
    view._download.click()
    wrong = preview(FIRST)
    client.answer("POST", HUB + "/plan", 200, wrong)
    assert view._confirmation is None
    assert "no corresponde" in view._detail.toPlainText()
    view._download.click()
    blocked = preview(SINGLE)
    blocked["plan"].update(status="blocked", reason="insufficient_space")
    client.answer("POST", HUB + "/plan", 200, blocked)
    assert view._confirmation is None and "Espacio insuficiente" in view._detail.toPlainText()


def test_cancel_progress_resume_and_library_signal(hub, qtbot):
    view, client = hub
    select_split(view, client)
    poll = start(view, client)
    poll(200, operation(OP_ID, "running"))
    assert view._progress.value() == 50
    assert view._progress_values["current_file"].text() == SECOND
    assert view._progress_values["files"].text() == "1 / 2"
    view._cancel.click()
    client.answer("POST", f"{OPERATIONS}/{OP_ID}/cancel", 202, operation(OP_ID, "cancelling"))
    assert "solicitada" in view._download_state.text() and not view._resume.isEnabled()
    view._poll()
    client.answer("GET", f"{OPERATIONS}/{OP_ID}", 200, operation(OP_ID, "cancelled"))
    assert view._download_state.text() == "Cancelada" and view._resume.isEnabled()
    completed = start(view, client, resume=True, identifier=NEXT_ID)
    result = {"artifact_id": "fixture", "selection": artifact(FIRST)}
    with qtbot.waitSignal(view.acquired) as signal:
        completed(200, operation(NEXT_ID, "succeeded", percent=100, reused_bytes=512,
                                 completed_files=2, registration="registered") | {"result": result})
    assert signal.args == [result]
    assert "512" in view._progress_values["reused_bytes"].text()
    assert view._library.isEnabled()


def test_late_cancel_keeps_polling_and_restart_expires_identifier(hub):
    view, client = hub
    select_split(view, client)
    poll = start(view, client)
    view._cancel.click()
    client.answer("POST", f"{OPERATIONS}/{OP_ID}/cancel", 409,
                  {"error_code": "MODEL_HUB_CANCEL_TOO_LATE"})
    assert "registro" in view._download_state.text() and view._timer.isActive()
    view.set_ready(False)
    assert client.aborted
    assert not view._timer.isActive() and not view._resume.isEnabled()
    poll(200, operation(OP_ID, "succeeded"))
    view.set_ready(True)
    client.answer("GET", f"{OPERATIONS}/{OP_ID}", 404, {"error_code": "MODEL_HUB_OPERATION_NOT_FOUND"})
    assert "caducado" in view._download_state.text() and view._resume.isEnabled()
    assert view._attempt[0].payload() == Selection(REPO, FIRST, COMMIT).payload()


@pytest.mark.parametrize("state,caption", [
    ("blocked", "Bloqueada"), ("failed", "Fallida"), ("reused", "Artefacto local reutilizado"),
])
def test_terminal_states(hub, state, caption):
    view, client = hub
    select_split(view, client)
    poll = start(view, client)
    poll(200, operation(OP_ID, state))
    assert view._download_state.text().startswith(caption)
    assert not view._timer.isActive() and not view._cancel.isEnabled()


def test_library_split_execution_gate_individual_chat_and_openvino(qtbot):
    win = MainWindow(model_hub=True)
    qtbot.addWidget(win)
    library = win._local_library
    gguf = {"model_id": REPO, "filename": SINGLE, "format": "GGUF", "state": "verified",
            "backend": "gguf", "content_id": "content", "artifact_id": "artifact"}
    split = dict(gguf, filename=FIRST, artifact_id="split", execution_available=False,
                 repository=REPO, revision=COMMIT, split={"entrypoint": FIRST, "size_bytes": 1024,
                 "files": [{"filename": FIRST}, {"filename": SECOND}], "package_content_id": "package"})
    ir = dict(gguf, filename="openvino_model.xml", format="OpenVINO IR", backend="openvino", artifact_id="ir")
    entries = parse_artifacts_response({"artifacts": [gguf, split, ir]})
    library.set_connected(True)
    library.set_http_artifacts(entries)
    by_name = {library._list.item(i, 0).data(256).filename: i for i in range(library._list.rowCount())}
    library._list.setCurrentCell(by_name[FIRST], 0)
    assert library.selected_artifact.size_bytes == 1024
    assert "Ejecución no disponible" in library._detail.toPlainText() and COMMIT in library._detail.toPlainText()
    assert not library._open_chat_button.isEnabled()
    assert not is_chat_compatible_artifact(library.selected_artifact)
    library._list.setCurrentCell(by_name[SINGLE], 0)
    assert library._open_chat_button.isEnabled()
    library._open_chat_button.click()
    assert win._sidebar.currentRow() == 3
    library._list.setCurrentCell(by_name["openvino_model.xml"], 0)
    assert library._open_openvino_button.isEnabled()


def test_close_invalidates_hub_before_late_response(qtbot):
    win = MainWindow(model_hub=True)
    qtbot.addWidget(win)
    win.show()
    view = win._model_hub
    view._client = client = DeferredClient()
    view.set_ready(True)
    view._input.setText("fixture")
    view._search.click()
    late, _ = client.take("GET", HUB + "/search")
    win.close()
    late(200, {"candidates": [{"repository": REPO}]})
    assert client.aborted and view._results.count() == 0 and not view._timer.isActive()


def test_private_core_seal_rejects_same_version_substitution(tmp_path):
    python = tmp_path / "bin" / "python"
    python.parent.mkdir()
    python.write_bytes(b"interpreter")
    python.chmod(0o700)
    site = tmp_path / "site"
    pkg = site / "castlearq"
    pkg.mkdir(parents=True)
    module = pkg / "main.py"
    module.write_text('VERSION = "0.9.0"\n')
    config = tmp_path / "pyvenv.cfg"
    config.write_text("include-system-site-packages = false\n")
    wheel = tmp_path / "castlearq-0.9.0.whl"
    wheel.write_bytes(b"candidate")
    hashes = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (python, config, wheel, module)}
    manifest = tmp_path / "core-pin.json"
    manifest.write_text(json.dumps({"python": str(python), "python_sha256": hashes[python],
        "site_packages": "site", "venv_sha256": hashes[config], "wheel": wheel.name,
        "wheel_sha256": hashes[wheel], "installed": {"castlearq/main.py": hashes[module]}}))
    seal = hashlib.sha256(manifest.read_bytes()).hexdigest()
    verify_candidate(manifest, seal, str(python))
    module.write_text('VERSION = "0.9.0"\nCHANGED = True\n')
    with pytest.raises(ValueError, match="candidato autorizado"):
        verify_candidate(manifest, seal, str(python))
