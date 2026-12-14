# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Async reader of Core's ``GET /v1/artifacts`` contract.

This service is the Desktop source of the full artifact identity
(``artifact_id`` / ``content_id`` / ``format`` / ``backend``) reported by
Core. It complements, and does not replace, the CLI-based local library
(``castlearq list --json``) which remains the source of Core's own store
state for downloads.

The query runs on a ``QThreadPool`` worker; a generation counter lets
``invalidate()`` drop results that arrive after the view is closed or the
request is superseded.
"""

from __future__ import annotations

from threading import RLock
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from castlearq_desktop.core.artifacts_client import (
    ArtifactEntry,
    ArtifactsError,
    ArtifactsResult,
    fetch_artifacts,
)


class ArtifactLibraryService(QObject):
    """Single-flight async reader of Core's ``GET /v1/artifacts``.

    Every artifact Core lists is delivered with its complete identity, so the
    UI can group artifacts by ``model_id`` and let the user select a concrete
    artifact before execution. No local resolution or guessing is performed.
    """

    started = Signal()
    finished = Signal(object, object)  # tuple[ArtifactEntry, ...], Optional[str] error
    failed = Signal(str)  # user message

    def __init__(
        self,
        *,
        fetch: Optional[Callable[..., bytes]] = None,
        thread_pool_factory: Optional[Any] = None,
        parent: Optional[Any] = None,
    ) -> None:
        super().__init__(parent)
        self._fetch = fetch
        self._thread_pool_factory = (
            thread_pool_factory if thread_pool_factory is not None else QThreadPool.globalInstance
        )
        self._generation = 0
        self._active_generation = 0
        self._bridge: _ArtifactBridge | None = None
        self._shutting_down = False

    @property
    def is_busy(self) -> bool:
        """Whether an artifact query is currently active."""
        return self._active_generation > 0

    def refresh(self) -> bool:
        """Start one artifact query. Returns False while another is active."""
        if self._active_generation > 0:
            return False
        if self._shutting_down:
            return False
        self._generation += 1
        self._active_generation = self._generation
        # The runnable keeps the bridge alive if the view is destroyed mid-query.
        bridge = _ArtifactBridge()
        runnable = _ArtifactRunnable(
            bridge,
            self._generation,
            self._fetch,
        )
        bridge.finished.connect(self._on_finished)
        bridge.failed.connect(self._on_failed)
        self._bridge = bridge
        self._thread_pool_factory().start(runnable)
        self.started.emit()
        return True

    def invalidate(self) -> None:
        """Drop an in-flight result (view closed / request superseded)."""
        self._active_generation = 0
        if self._bridge is not None:
            self._bridge.discard()
            self._bridge = None

    def close(self) -> None:
        """Stop accepting queries and release the active one."""
        self._shutting_down = True
        self.invalidate()

    # -- internal handlers --------------------------------------------------

    def _on_finished(self, generation: int, result: ArtifactsResult) -> None:
        if generation != self._active_generation:
            return  # stale result after invalidation
        self._active_generation = 0
        self._bridge = None
        self.finished.emit(result.artifacts, result.error)

    def _on_failed(self, generation: int, message: str) -> None:
        if generation != self._active_generation:
            return
        self._active_generation = 0
        self._bridge = None
        self.failed.emit(message)


class _ArtifactBridge(QObject):
    finished = Signal(object, object)
    failed = Signal(int, str)

    def __init__(self) -> None:
        super().__init__()
        self._delivery_lock = RLock()
        self._discarded = False

    @property
    def discarded(self) -> bool:
        with self._delivery_lock:
            return self._discarded

    def discard(self) -> None:
        # Serialize invalidation with delivery. The lock covers signals, never
        # the HTTP request, so window close can retire an in-flight query.
        with self._delivery_lock:
            self._discarded = True

    def deliver(self, generation: int, result: ArtifactsResult) -> None:
        with self._delivery_lock:
            if not self._discarded:
                self.finished.emit(generation, result)

    def report_failure(self, generation: int, message: str) -> None:
        with self._delivery_lock:
            if not self._discarded:
                self.failed.emit(generation, message)


class _ArtifactRunnable(QRunnable):
    def __init__(
        self,
        bridge: _ArtifactBridge,
        generation: int,
        fetch: Optional[Callable[..., bytes]],
    ) -> None:
        super().__init__()
        self._bridge = bridge
        self._generation = generation
        self._fetch = fetch
        self.setAutoDelete(True)

    def run(self) -> None:
        if self._bridge.discarded:
            return
        try:
            result = fetch_artifacts(fetch=self._fetch)
        except ArtifactsError as exc:
            self._bridge.report_failure(self._generation, exc.user_message)
            return
        except Exception:  # noqa: BLE001 - never leak internals to the view
            self._bridge.report_failure(
                self._generation, "No se pudo consultar la biblioteca de artefactos de Core."
            )
            return
        self._bridge.deliver(self._generation, result)


__all__ = ["ArtifactLibraryService", "ArtifactEntry"]
