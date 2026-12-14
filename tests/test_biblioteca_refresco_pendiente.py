# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Regresión: el refresco HTTP de Biblioteca pos-importación no debe perderse.

Reproduce el defecto en el que ``MainWindow._refresh_hub_library`` ignora el
``False`` devuelto por ``ArtifactLibraryService.refresh`` mientras una consulta
``GET /v1/artifacts`` está activa (single-flight), de modo que el refresco
solicitado al terminar de importar un GGUF queda perdido y Biblioteca muestra
una vista obsoleta.

Usa el servicio real ``ArtifactLibraryService`` sobre un ``fetch`` de prueba
bloqueado por un ``threading.Event``; sin Core, sin red ni inferencias.
"""

from __future__ import annotations

import threading
import time
from unittest.mock import MagicMock

import pytest

from PySide6.QtWidgets import QApplication

from castlearq_desktop.core.artifact_library_service import ArtifactLibraryService
from castlearq_desktop.core.interpreter_settings import InterpreterSettingsStore
from castlearq_desktop.ui.main_window import MainWindow

PAYLOAD_OK = b'{"schema":"castlearq","command":"artifacts","payload":{"artifacts":[]}}'
PAYLOAD_BAD = b"no-es-un-catalogo-valido"


class _FakeSettings:
    def __init__(self):
        self.data = {}

    def value(self, key, default=None, **kwargs):
        return self.data.get(key, default)

    def setValue(self, key, value):
        self.data[key] = value

    def remove(self, key):
        self.data.pop(key, None)

    def sync(self):
        pass


class _BlockingFetch:
    """Callable ``fetch`` de prueba: cuenta llamadas y bloquea hasta ``release``."""

    def __init__(self, first_bad: bool = False):
        self.calls = 0
        self.release = threading.Event()
        self.first_bad = first_bad
        self._lock = threading.Lock()
        self._active = 0
        self.max_concurrent = 0

    def __call__(self, *args, **kwargs):
        with self._lock:
            self.calls += 1
            self._active += 1
            self.max_concurrent = max(self.max_concurrent, self._active)
        try:
            self.release.wait(10)
            if self.first_bad and self.calls == 1:
                return PAYLOAD_BAD
            return PAYLOAD_OK
        finally:
            with self._lock:
                self._active -= 1


@pytest.fixture()
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _window(app) -> MainWindow:
    store = InterpreterSettingsStore(_FakeSettings())
    return MainWindow(interpreter_settings=store)


def _install_service(window: MainWindow, fetch: _BlockingFetch) -> ArtifactLibraryService:
    """Reemplaza el servicio por uno real con ``fetch`` bloqueado y cableado."""
    service = ArtifactLibraryService(fetch=fetch)
    service.started.connect(window._on_artifacts_started)
    service.finished.connect(window._on_artifacts_finished)
    service.failed.connect(window._on_artifacts_failed)
    window._artifact_library_service = service
    return service


def _prepare(window: MainWindow) -> _BlockingFetch:
    window._last_readiness_ready = True
    window._local_library_service = MagicMock(is_busy=False)
    fetch = _BlockingFetch()
    _install_service(window, fetch)
    return fetch


def _pump(app: QApplication, predicate, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return predicate()


def _settle(app: QApplication, service: ArtifactLibraryService, extra_events: int = 5) -> None:
    """Espera a que termine la consulta activa y drena señales pendientes."""
    assert _pump(app, lambda: not service.is_busy), "la consulta no terminó a tiempo"
    for _ in range(extra_events):
        app.processEvents()
        time.sleep(0.02)


def test_refresh_pos_importacion_no_perdido(app) -> None:
    """El refresco solicitado con GET activo debe ejecutarse al terminar."""
    window = _window(app)
    try:
        fetch = _prepare(window)

        # 1. El usuario abre Biblioteca: consulta HTTP en curso (bloqueada).
        service = window._artifact_library_service
        assert service.refresh() is True
        assert service.is_busy
        assert _pump(app, lambda: fetch.calls >= 1), "el GET simulado no inició"

        # 2. Termina la importación GGUF mientras la consulta sigue activa.
        window._refresh_hub_library()

        # 3. Termina la primera consulta; debe reprogramarse el refresco.
        fetch.release.set()
        assert _pump(app, lambda: fetch.calls >= 2), (
            "refresco pos-importación perdido: GET /v1/artifacts no se reprogramó"
        )
        _settle(app, service)

        assert fetch.calls == 2, "no debe generarse más de una consulta adicional"
        assert fetch.max_concurrent == 1, "no debe haber consultas concurrentes"
        assert window._pending_artifacts_refresh is False
    finally:
        window.close()


def test_refresco_pendiente_sin_duplicados(app) -> None:
    """Varias solicitudes con GET activo producen una sola reposición."""
    window = _window(app)
    try:
        fetch = _prepare(window)
        service = window._artifact_library_service
        assert service.refresh() is True
        assert _pump(app, lambda: fetch.calls >= 1)

        # Tres solicitudes pos-importación consecutivas con la consulta activa.
        window._refresh_hub_library()
        window._refresh_hub_library()
        window._refresh_hub_library()

        fetch.release.set()
        assert _pump(app, lambda: fetch.calls >= 2), "el refresco pendiente no se ejecutó"
        _settle(app, service)

        assert fetch.calls == 2, "el refresco pendiente se duplicó"
        assert fetch.max_concurrent == 1
        assert window._pending_artifacts_refresh is False
    finally:
        window.close()


def test_refresco_pendiente_consume_en_ruta_de_error(app) -> None:
    """La ruta de error consume el pendiente y reintenta una sola vez."""
    window = _window(app)
    try:
        fetch = _BlockingFetch(first_bad=True)
        window._last_readiness_ready = True
        window._local_library_service = MagicMock(is_busy=False)
        service = _install_service(window, fetch)

        assert service.refresh() is True
        assert _pump(app, lambda: fetch.calls >= 1)
        window._refresh_hub_library()

        fetch.release.set()
        # La primera consulta falla (catálogo inválido) y el pendiente se
        # consume con un único reintento que responde bien.
        assert _pump(app, lambda: fetch.calls >= 2), "el pendiente no se consumió al fallar"
        _settle(app, service)
        for _ in range(10):
            app.processEvents()
            time.sleep(0.02)

        assert fetch.calls == 2, "el reintento del pendiente no debe repetirse en bucle"
        assert window._pending_artifacts_refresh is False
    finally:
        window.close()


def test_cierre_no_lanza_refresco_pendiente(app) -> None:
    """Con el refresco pendiente, cerrar Desktop no dispara consultas nuevas."""
    window = _window(app)
    fetch = _BlockingFetch()
    service = _install_service(window, fetch)
    window._last_readiness_ready = True
    window._local_library_service = MagicMock(is_busy=False)

    assert service.refresh() is True
    assert _pump(app, lambda: fetch.calls >= 1)
    window._refresh_hub_library()

    window.close()
    fetch.release.set()
    for _ in range(10):
        app.processEvents()
        time.sleep(0.02)

    assert fetch.calls == 1, "el cierre no debe originar una nueva consulta"
