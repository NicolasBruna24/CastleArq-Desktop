# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Show context choices for one GGUF artifact and device."""

import re

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QComboBox

from castlearq_desktop.core.artifacts_client import ChatContextProfiles


class ContextComboBox(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._policy = None
        self._default = None
        self._request_only = False
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)

    def set_choices(
        self, capability: ChatContextProfiles | None, device: str, preferred: int | None = None,
        *, announced_default: int | None = None,
    ) -> bool:
        self._request_only = False
        profiles = capability.profiles.get(device, ()) if capability is not None else ()
        pending = capability.pending.get(device, ()) if capability is not None else ()
        self._policy = capability.flexible.get(device) if capability is not None else None
        self._default = capability.default_tokens if profiles else None
        if announced_default is not None and (
            self._policy.allows(announced_default) if self._policy is not None else announced_default in profiles
        ):
            self._default = announced_default
        with QSignalBlocker(self):
            self.clear()
            self.setEditable(self._policy is not None)
            if not profiles:
                return False
            selected = self._default if preferred is None else preferred
            if self._policy is not None:
                self.setCompleter(None)
                for size in sorted({self._default, *self._policy.suggested_tokens}):
                    self.addItem(str(size), size)
                self.setCurrentIndex(self.findData(selected))
                self.setEditText(str(selected))
            else:
                for size in sorted(set(profiles) | set(pending)):
                    if size in profiles:
                        label = f"{size} tokens" + (" (predeterminado)" if size == self._default else "")
                        self.addItem(label, size)
                    else:
                        self.addItem(f"{size} tokens (pendiente de validación)")
                        self.model().item(self.count() - 1).setEnabled(False)
                self.setCurrentIndex(self.findData(selected))
        return True

    def accepts(self, size: int) -> bool:
        if self._policy is not None:
            return self._policy.allows(size)
        return self.findData(size) >= 0

    def set_requested_default(self, default: int, preferred: int | None = None) -> bool:
        self._request_only = True
        self._policy = None
        self._default = default
        with QSignalBlocker(self):
            self.clear()
            self.setEditable(False)
            self.addItem(str(default), default)
            self.setCurrentIndex(0 if preferred in (None, default) else -1)
        return True

    def selected_context(self) -> int | None:
        if self._policy is None:
            return self.currentData()
        text = self.currentText()
        if not re.fullmatch(r"[0-9]{1,10}", text):
            return None
        size = int(text)
        return size if self._policy.allows(size) else None

    def context_hint(self) -> str:
        if self._request_only:
            if self.selected_context() is None:
                return "El contexto guardado no está anunciado. Selecciona el valor ofrecido."
            return f"{self._default} tokens solicitados. Core comprobará el contexto efectivo."
        if self._policy is None:
            return ""
        policy = self._policy
        prefix = "Valor no permitido. " if self.selected_context() is None else ""
        return (
            f"{prefix}{policy.min_tokens}–{policy.max_tokens} tokens, paso de {policy.step_tokens}. "
            f"Predeterminado {self._default}. Core verificará el tamaño al abrir."
        )
