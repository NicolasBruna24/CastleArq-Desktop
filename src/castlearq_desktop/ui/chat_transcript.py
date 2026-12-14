# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Native plain-text conversation presentation and copying."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QTextBlockFormat, QTextCharFormat, QTextCursor, QFont
from PySide6.QtWidgets import QApplication, QPlainTextEdit, QTextBrowser

from castlearq_desktop.ui.styles import COLOR_SELECTED, COLOR_STATE_INFO, COLOR_SURFACE, COLOR_TEXT_SECONDARY


class Composer(QPlainTextEdit):
    submit_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(54)
        self.setMaximumHeight(54)
        self.setTabChangesFocus(True)
        self.setAccessibleName("Mensaje para el chat")
        self.blockCountChanged.connect(self._resize_for_text)

    def _resize_for_text(self, count):
        height = min(111, 54 + max(0, count - 2) * self.fontMetrics().lineSpacing())
        self.setFixedHeight(height)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.modifiers() == Qt.KeyboardModifier.NoModifier:
                self.submit_requested.emit()
                event.accept()
                return
        super().keyPressEvent(event)


class ChatTranscript(QTextBrowser):
    response_available = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setAccessibleName("Mensajes de la conversación")
        self.document().setDocumentMargin(14)
        self._last_response = None

    def clear(self):
        super().clear()
        self._last_response = None
        self.response_available.emit(False)

    def add_message(self, author, body, role, *, line_break=False, copyable=True):
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        block = QTextBlockFormat()
        block.setTopMargin(8)
        block.setBottomMargin(12)
        block.setLeftMargin(10 if role != "user" else 26)
        block.setRightMargin(10 if role == "user" else 24)
        if role == "user":
            block.setBackground(QColor(COLOR_SELECTED))
        elif role == "assistant":
            block.setBackground(QColor(COLOR_SURFACE))
        if not cursor.atStart():
            cursor.insertBlock(block)
        else:
            cursor.setBlockFormat(block)

        style = QTextCharFormat()
        style.setFontWeight(QFont.Weight.DemiBold)
        if role == "user":
            style.setForeground(QColor(COLOR_STATE_INFO))
        elif role == "notice":
            style.setForeground(QColor(COLOR_TEXT_SECONDARY))
        if author:
            cursor.insertText(author + ("\u2028" if line_break else ": "), style)
        cursor.insertText(body.replace("\n", "\u2028"), QTextCharFormat())
        self.setTextCursor(cursor)
        self.ensureCursorVisible()
        if role == "assistant" and body and copyable:
            self._last_response = body
            self.response_available.emit(True)

    @property
    def can_copy_response(self):
        return self._last_response is not None

    def copy_response(self):
        if self._last_response is not None:
            QApplication.clipboard().setText(self._last_response)
