"""Second visual delivery: authoritative inventory and observed session activity."""
from types import SimpleNamespace

from PySide6.QtCore import Qt

from castlearq_desktop.core.artifacts_client import parse_artifacts_response
from castlearq_desktop.core.download_service import StoreInfo
from castlearq_desktop.core.model_hub_client import OPERATIONS
from castlearq_desktop.ui.main_window import MainWindow
from castlearq_desktop.ui.shell import HUB, LIBRARY

from test_model_hub_view import OP_ID, operation, select_split, start


def test_private_library_shows_core_store_with_independent_http_states(qtbot):
    win = MainWindow(model_hub=True)
    qtbot.addWidget(win)
    library = win._local_library
    win._sidebar.setCurrentRow(LIBRARY)
    assert "desconectado" in library._status.text()
    assert "sin consultar" in library._store_label.text()
    assert not library._button.isEnabled()

    win._last_readiness_ready = True
    library.set_connected(True)
    win._on_local_library_finished([], StoreInfo("/fixture/private/models", "xdg", False))
    library.show_http_loading()
    assert "Consultando" in library._status.text()
    win._on_artifacts_failed("Core no respondió")
    assert "vacía" not in library._status.text()
    assert "/fixture/private/models" in library._store_label.text()
    win._on_artifacts_finished(())
    assert "vacía" in library._status.text()
    library._message.button.click()
    assert win._sidebar.currentRow() == HUB


def test_library_filter_preserves_concrete_selection_and_blocks_stale_offers(qtbot):
    win = MainWindow(model_hub=True)
    qtbot.addWidget(win)
    win._last_readiness_ready = True
    library = win._local_library
    library.set_connected(True)
    base = {"model_id": "fixture/duplicate", "filename": "fixture.gguf",
            "backend": "gguf", "format": "GGUF", "state": "downloaded"}
    data = parse_artifacts_response({"artifacts": [
        dict(base, artifact_id="a", content_id="1", quantization="Q4"),
        dict(base, artifact_id="b", content_id="2", quantization="Q8", execution_available=False),
    ]})
    win._on_artifacts_finished(data)
    library._list.setCurrentCell(0, 3)
    first = library.selected_artifact
    assert first.artifact_id == "a" and library._open_chat_button.isEnabled()
    library._filter.setText("DUPLICATE q8")
    assert library._list.isRowHidden(0) and not library._list.isRowHidden(1)
    library._list.setCurrentCell(1, 5)
    assert library.selected_artifact.artifact_id == "b"
    assert library._list.item(1, 5).text() == "Bloqueada"
    assert not library._open_chat_button.isEnabled()
    library.clear_filter()
    library._list.setCurrentCell(0, 0)
    win._on_artifacts_failed("Core no respondió")
    assert "última consulta válida" in library._status.text()
    assert not library._open_chat_button.isEnabled()
    assert library._list.item(0, 0).data(Qt.ItemDataRole.UserRole).artifact_id == "a"


def test_open_acquired_library_resolves_duplicate_filenames_by_ids(qtbot):
    from test_model_hub_view import REPO, FIRST, artifact

    win = MainWindow(model_hub=True)
    qtbot.addWidget(win)
    library = win._local_library
    library.set_connected(True)
    win._last_readiness_ready = True
    win._artifact_library_service.refresh = lambda: True
    win._local_library_service.refresh = lambda: True
    result = {"selection": artifact(FIRST), "model_id": REPO, "artifact_id": "matching",
              "content_id": "correct"}
    win._open_acquired_library(result)
    assert win._sidebar.currentRow() == LIBRARY
    entries = [SimpleNamespace(model_id=REPO, filename=FIRST, artifact_id=aid, content_id=cid)
               for aid, cid in (("different", "incorrect"), ("matching", "correct"))]
    library.set_http_artifacts(entries)
    assert library.selected_artifact.artifact_id == "matching"
    assert library.selected_artifact.content_id == "correct"


def test_history_is_empty_until_terminal_and_deduplicates(qtbot):
    from test_model_hub_view import DeferredClient
    from castlearq_desktop.ui.model_hub_view import ModelHubView

    client = DeferredClient()
    view = ModelHubView(client=client)
    qtbot.addWidget(view)
    view.set_ready(True)
    view._timer.setInterval(60_000)
    assert view._download_history.rowCount() == 0
    select_split(view, client)
    poll = start(view, client)
    assert view._download_history.rowCount() == 0
    view._cancel.click()
    client.answer("POST", f"{OPERATIONS}/{OP_ID}/cancel", 409,
                  {"error_code": "MODEL_HUB_CANCEL_TOO_LATE"})
    assert view._download_history.rowCount() == 0
    assert "registro" in view._download_state.text()
    finished = operation(OP_ID, "succeeded") | {"result": {"artifact_id": "finished"}}
    poll(200, finished)
    assert view._download_history.rowCount() == 1
    poll(200, finished)
    assert view._download_history.rowCount() == 1
    view._download_history.setCurrentCell(0, 0)
    assert view._history_action.text() == "Abrir Biblioteca"
