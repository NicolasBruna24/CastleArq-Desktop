"""Presentation and accessibility checks for the native Chat workspace."""
from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from castlearq_desktop.storage.conversation_store import ConversationStore
from castlearq_desktop.ui.chat_transcript import ChatTranscript
from castlearq_desktop.ui.chat_view import ChatView
from test_chat_view import ARTIFACT, FakeService


def test_chat_empty_and_unadmitted_inventory_are_distinct(qtbot):
    view = ChatView(FakeService())
    qtbot.addWidget(view)
    assert view._runtime_badge.text() == "Core desconectado"
    view.set_core_connection(True)
    assert view._runtime_badge.text() == "Chat no admitido"
    view.set_chat_supported(True)
    view.set_inventory(())
    assert view._empty.title.text() == "Biblioteca vacía"
    view.set_inventory((replace(ARTIFACT, execution_available=False),))
    assert view._model_selector.count() == 0
    assert "modelos admitidos" in view._empty.title.text()
    assert not view._empty.button.isHidden()


def test_local_selector_keeps_exact_artifact_and_excludes_blocked_twins(qtbot):
    service = FakeService()
    view = ChatView(service)
    qtbot.addWidget(view)
    artifacts = [replace(ARTIFACT, content_id=str(index) * 64, artifact_id=str(index))
                 for index in range(1, 4)]
    artifacts[2] = replace(artifacts[2], execution_available=False)
    view.set_chat_supported(True)
    view.set_inventory(artifacts)
    assert view._model_selector.count() == 2 and view._model_selector.currentIndex() == -1
    assert view._model_selector.itemText(0) != view._model_selector.itemText(1)
    view._model_selector.setCurrentIndex(1)
    assert view._artifact == artifacts[1]
    view.set_inventory(tuple(reversed(artifacts)))
    assert view._model_selector.currentData() == artifacts[1]
    view._start_button.click()
    assert service.opened[-1][-2:] == (artifacts[1].artifact_id, artifacts[1].content_id)


def test_keyboard_composer_and_foldable_controls(qtbot):
    service = FakeService()
    view = ChatView(service)
    qtbot.addWidget(view)
    view.resize(1150, 740)
    view.show()
    view.set_chat_supported(True)
    view.set_artifact(ARTIFACT)
    view._start_button.click()
    service.session_opened.emit("session", ARTIFACT.model_id)
    assert view._settings_panel.isHidden()
    qtbot.keyClick(view._settings_button, Qt.Key.Key_Space)
    assert view._settings_panel.isVisible()
    qtbot.keyClick(view._settings_button, Qt.Key.Key_Space)
    assert view._settings_panel.isHidden()
    view._prompt.setPlainText("Primera línea")
    view._prompt.moveCursor(view._prompt.textCursor().MoveOperation.End)
    qtbot.keyClick(view._prompt, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert view._prompt.toPlainText() == "Primera línea\n"
    qtbot.keyClicks(view._prompt, "Segunda")
    qtbot.keyClick(view._prompt, Qt.Key.Key_Return)
    assert service.turns == ["Primera línea\nSegunda"]
    assert view._runtime_badge.text() == "Generando"
    service.turn_completed.emit("Respuesta final", 1)
    assert "Asistente (1): Respuesta final" in view._history.toPlainText()


def test_transcript_handles_model_html_as_selectable_literal_text(qtbot):
    transcript = ChatTranscript()
    qtbot.addWidget(transcript)
    text = "<script>test</script>\n\n<b>Respuesta</b>"
    transcript.add_message("Asistente", text, "assistant")
    assert text in transcript.toPlainText()
    assert transcript.document().blockCount() == 1
    assert "&lt;script&gt;test&lt;/script&gt;" in transcript.toHtml()
    assert not transcript.openExternalLinks()
    transcript.copy_response()
    assert QApplication.clipboard().text() == text
    transcript.clear()
    assert not transcript.can_copy_response


def test_offline_history_occupies_main_area_and_new_chat_restores_composer(qtbot, tmp_path):
    store = ConversationStore(str(tmp_path / "conversaciones.sqlite3"))
    store.save_conversation("fixture", (
        {"role": "user", "content": "Consulta guardada"},
        {"role": "assistant", "content": "Confirmado"},
    ), model_id="fixture-model")
    service = FakeService()
    view = ChatView(service, store)
    qtbot.addWidget(view)
    view.show()
    panel = view.history_panel
    qtbot.waitUntil(lambda: panel.entries.count() == 1)
    panel.entries.setCurrentRow(0)
    qtbot.waitUntil(lambda: view._conversation_stack.currentWidget() is panel.transcript)
    assert "Asistente\nConfirmado" in panel.transcript.toPlainText()
    assert not service.opened and view._composer.isHidden()
    panel.new_requested.emit()
    assert view._preview is None and not view._composer.isHidden()
