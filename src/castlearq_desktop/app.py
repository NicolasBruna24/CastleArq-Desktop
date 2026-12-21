# Copyright 2026 Nicolas Bruna
#
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Application bootstrap, composition root, and Qt application lifecycle.

This module owns creation of the ``QApplication`` and the top-level ``exec``
loop, and acts as the composition root: it constructs the production
dependencies (settings store, monotonic clock, ``CoreStartupCoordinator``) and
the application-level ``StartupController``, wires the controller into the main
window, and owns the controller for the whole application lifetime
independently of the window (ADR-0002 D7).

It performs no Core orchestration itself: process launch, readiness, and
shutdown are delegated to the controller. The only policy it owns is translating
a terminal ``SHUTDOWN_FAILED`` outcome into a non-zero process exit code.
"""

from __future__ import annotations
import logging
import logging.handlers
import os

import sys
from typing import List, Optional

from PySide6.QtCore import QLockFile, QThreadPool, QTimer
from PySide6.QtWidgets import QApplication

from castlearq_desktop import APP_NAME, ORGANIZATION_DOMAIN, ORGANIZATION_NAME
from castlearq_desktop.core.contracts import VersionAdmission
from castlearq_desktop.core.interpreter_settings import create_interpreter_settings
from castlearq_desktop.core.lifecycle_manager import LifecycleState
from castlearq_desktop.core.lifecycle_manager import ObservedLlamaServer
from castlearq_desktop.core.startup_controller import MonotonicClock, StartupController
from castlearq_desktop.core.startup_coordinator import CoreStartupCoordinator
from castlearq_desktop.ui.main_window import MainWindow
from castlearq_desktop.ui.styles import apply_app_theme


def create_application(argv: Optional[List[str]] = None) -> QApplication:
    """Create (or reuse) the Qt application and apply the approved identity.

    Reuses an existing ``QApplication`` instance when one is already present so
    that the application identity is configured exactly once. No Core process is
    created, requested, or contacted here.
    """
    app = QApplication.instance() or QApplication(argv or [])
    app.setOrganizationName(ORGANIZATION_NAME)
    app.setOrganizationDomain(ORGANIZATION_DOMAIN)
    app.setApplicationName(APP_NAME)
    apply_app_theme(app)
    return app


def shutdown_exit_code(state: object) -> int:
    """Map a terminal shutdown outcome to a process exit code (ADR-0002 D7).

    ``SHUTDOWN_FAILED`` (the application-level deadline expired without a
    confirmed child exit) is the only outcome that yields a non-zero code; a
    confirmed exit (``STOPPED``) yields ``0``.
    """
    return 1 if state is LifecycleState.SHUTDOWN_FAILED else 0


#: Loggers whose DEBUG messages are enabled only when opt-in readiness
#: debugging is requested through the environment variable.
_READINESS_LOGGERS = (
    "castlearq_desktop.core.readiness_qt_transport",
    "castlearq_desktop.ui.main_window",
    "castlearq_desktop.core.download_service",
)

#: Maximum size (bytes) for each readiness debug log file before rotation.
_READINESS_LOG_MAX_BYTES = 2 * 1024 * 1024

#: Number of backup files to keep when rotating.
_READINESS_LOG_BACKUP_COUNT = 1

#: Log message format: ``timestamp | logger | level | message``.
_READINESS_LOG_FORMAT = "%(asctime)s | %(name)s | %(levelname)s | %(message)s"


def _readiness_log_path() -> str:
    """Return the temporary log file path including the current process PID."""
    return f"/tmp/castlearq_desktop_readiness_debug.{os.getpid()}.log"


def _configure_readiness_debug_logging() -> None:
    """Configure file logging for the readiness loggers (opt-in).

    Installs a rotating ``FileHandler`` on each readiness logger so that
    DEBUG messages are captured without touching the root logger nor enabling
    DEBUG globally. If the file cannot be created or configured, a clear
    message is written to ``stderr`` and readiness is left untouched.
    """
    log_file = _readiness_log_path()
    logger_names = _READINESS_LOGGERS

    # Locate an existing reusable handler before opening a new file.
    existing_handler = None
    for logger_name in logger_names:
        logger = logging.getLogger(logger_name)
        for h in logger.handlers:
            if (
                isinstance(h, logging.handlers.RotatingFileHandler)
                and getattr(h, "baseFilename", None) == log_file
            ):
                existing_handler = h
                break
        if existing_handler is not None:
            break

    created_handler = None
    handler = existing_handler
    try:
        if existing_handler is None:
            # No reusable handler found; create a single shared one.
            created_handler = logging.handlers.RotatingFileHandler(
                log_file,
                maxBytes=_READINESS_LOG_MAX_BYTES,
                backupCount=_READINESS_LOG_BACKUP_COUNT,
                encoding="utf-8",
            )
            created_handler.setLevel(logging.DEBUG)
            created_handler.setFormatter(logging.Formatter(_READINESS_LOG_FORMAT))
            handler = created_handler
        # else: reuse the existing handler in all loggers.
    except Exception as exc:
        # Handler configuration failed (OSError or anything else): report it on
        # stderr but keep going, so that the DEBUG level of every readiness
        # logger is still restored. Logging diagnostics must never abort the
        # application startup.
        if created_handler is not None:
            try:
                created_handler.close()
            except Exception:
                pass
            created_handler = None
        handler = None
        sys.stderr.write(
            f"castlearq-desktop: could not configure readiness debug logging: {exc}\n"
        )

    # Install the handler (reused or newly created) into each readiness logger.
    for logger_name in logger_names:
        logger = logging.getLogger(logger_name)
        if handler is not None:
            try:
                if not any(
                    isinstance(h, logging.handlers.RotatingFileHandler)
                    and getattr(h, "baseFilename", None) == log_file
                    for h in logger.handlers
                ):
                    # Reuse or install a single shared file handle.
                    logger.addHandler(handler)
            except Exception as exc:  # pragma: no cover - defensive
                sys.stderr.write(
                    f"castlearq-desktop: readiness debug logging for "
                    f"{logger_name} could not be configured: {exc}\n"
                )

        # Ensure the logger's DEBUG level is restored, regardless of whether a
        # handler was added successfully. Failures are reported but never abort
        # startup.
        try:
            logger.setLevel(logging.DEBUG)
        except Exception as exc:  # pragma: no cover - defensive
            sys.stderr.write(
                f"castlearq-desktop: readiness debug logging for "
                f"{logger_name} could not set level: {exc}\n"
            )

    # Close only the handler this call created, and only if it is not
    # installed in any logger. Never close a handler that already existed.
    if created_handler is not None:
        try:
            still_installed = any(
                h is created_handler
                for logger_name in logger_names
                for h in logging.getLogger(logger_name).handlers
            )
            if not still_installed:
                created_handler.close()
        except Exception:
            pass


def _resolve_public_gguf_runtime(observed_runtime, *, deb_pin=None):
    """Resolve the persisted public GGUF/Vulkan profile, when one exists.

Composition helper used only when no private environment-driven observed
runtime is configured: it loads the single profile persisted under the XDG
configuration convention and revalidates it against the installed runtime.
Returns ``(observed_runtime, store, issues)``. An unconfigured, disabled,
invalid, or unreadable profile never activates: the runtime stays ``None``
and every issue is reported, while Core and the non-inference features keep
working. A private runtime is returned untouched and the public store is
never consulted.
    """
    if observed_runtime is not None:
        return observed_runtime, None, []
    from subprocess import TimeoutExpired
    from castlearq_desktop.core.gguf_profile import (
        GgufProfileStore,
        GgufProfileStoreError,
        resolve_saved_profile,
    )

    store = GgufProfileStore.for_desktop()
    try:
        saved_profile = store.load()
        if deb_pin is not None:
            from .core.deb_profile import migrate
            saved_profile = migrate(store, saved_profile, deb_pin)
    except (GgufProfileStoreError, OSError, ValueError, TimeoutExpired) as error:
        if deb_pin is not None:
            return None, store, [str(error) if isinstance(error, ValueError) else "No se pudo verificar o guardar el perfil de GPU."]
        print(error, file=sys.stderr)
        saved_profile = None
    runtime, issues = resolve_saved_profile(saved_profile)
    for issue in issues:
        print(f"Perfil GGUF/Vulkan no activado: {issue}", file=sys.stderr)
    return runtime, store, list(issues)


def main(argv: Optional[List[str]] = None, *, deb=None) -> int:
    """Run the application shell and return a process exit code.

    Acts as the composition root: builds the production dependencies and the
    ``StartupController``, injects the controller into the window, and keeps the
    controller alive for the whole run (ADR-0002 D7). Window close is routed
    through the controller, which coordinates a non-blocking shutdown; the event
    loop is allowed to end only after a terminal shutdown outcome, at which
    point a ``SHUTDOWN_FAILED`` outcome is translated into a non-zero exit code.
    """
    if os.environ.get("CASTLEARQ_READINESS_DEBUG") == "1":
        _configure_readiness_debug_logging()

    try:
        observed_runtime = ObservedLlamaServer.from_environment(os.environ)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2

    app = create_application(argv)

    settings = create_interpreter_settings()
    private_core_python = os.environ.get("CASTLEARQ_DESKTOP_PRIVATE_CORE_PYTHON")
    private_core_version = "0.10.0" if private_core_python is not None else None
    pin = os.environ.get("CASTLEARQ_DESKTOP_MODEL_HUB_PIN")
    core_check = None
    private_identity = None
    private_lock = None
    if (private_core_python is None) != (pin is None):
        print("El perfil privado requiere el intérprete y el manifiesto del Core autorizado.", file=sys.stderr)
        return 2
    if deb is not None:
        app.setDesktopFileName("dev.nicobrunaf.CastleArq")
        private_identity, core_check = deb
        if not pin or private_identity["python"] != private_core_python:
            return 2
        private_core_version = private_identity["version"]
    elif pin is not None:
        from functools import partial
        from castlearq_desktop.core.private_core import CANDIDATE_SEAL, verify_candidate

        core_check = partial(verify_candidate, pin, CANDIDATE_SEAL, private_core_python)
        try:
            private_identity = core_check()
        except (OSError, ValueError, KeyError, TypeError):
            print("La instalación del Core privado no coincide con el candidato autorizado.", file=sys.stderr)
            return 2
    if private_core_python is not None:
        if not os.path.isabs(private_core_python) or not os.access(private_core_python, os.X_OK):
            print("El intérprete privado de Core no es ejecutable.", file=sys.stderr)
            return 2
        # Hold the verified candidate's lock across admission, launch and close.
        # Two Desktop processes must not both see an unoccupied port and race to launch.
        lock_dir = os.environ["XDG_STATE_HOME"] if deb is not None else os.path.dirname(pin)
        lock_path = os.path.join(lock_dir, ".private-desktop.lock")
        private_lock = QLockFile(lock_path)
        private_lock.setStaleLockTime(0)
        if not private_lock.tryLock(0):
            print("No se pudo reservar el candidato privado. Comprueba si su Desktop ya está abierto.",
                  file=sys.stderr)
            return 2
        settings.save(private_core_python)
    observed_runtime, gguf_profile_store, gguf_profile_issues = _resolve_public_gguf_runtime(
        observed_runtime, deb_pin=private_identity if deb is not None else None,
    )
    if deb is not None and gguf_profile_issues:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QMessageBox
        dialog = QMessageBox()
        dialog.setWindowTitle("CastleArq Desktop")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText("Vulkan no se activó. Se conserva tu configuración.")
        dialog.setInformativeText(gguf_profile_issues[0] + "\nAbre Hardware y runtimes para verificar la GPU.")
        proceed = dialog.addButton("Abrir sin Vulkan", QMessageBox.ButtonRole.AcceptRole)
        cancel = dialog.addButton("Salir", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.exec()
        if dialog.clickedButton() != proceed:
            return 2
    clock = MonotonicClock()
    # DEC-A (conservative admission): the static input stays NOT_EVALUATED
    # (fail-closed); per-pass dynamics engage through the coordinator's
    # installed-version provider, and production READY requires a matched
    # version that is explicitly allowlisted — currently 0.5.1, 0.6.0, or
    # 0.6.1 (see
    # core/version_admission.py).
    #
    # The installed-version probe is a bounded blocking subprocess (5 s), so
    # production runs it on a worker instead of on the GUI thread. The pool is
    # injected here rather than defaulted inside the coordinator so the
    # deterministic tests keep their synchronous behaviour.
    coordinator = CoreStartupCoordinator(
        settings=settings,
        clock=clock,
        api_contract=VersionAdmission.NOT_EVALUATED,
        probe_pool=QThreadPool.globalInstance(),
        observed_runtime=observed_runtime,
        private_core_python=private_core_python,
        private_core_check=core_check,
        **({"supported_versions": frozenset({private_core_version})} if private_core_version else {}),
    )
    controller = StartupController(coordinator)

    auto_start = private_identity is not None and os.environ.get("CASTLEARQ_DESKTOP_AUTOSTART") == "1"
    window = MainWindow(
        interpreter_settings=settings, controller=controller,
        observed_content_id=observed_runtime.content_id if observed_runtime else None,
        private_core_version=private_core_version,
        private_identity=private_identity, auto_start=auto_start,
        model_hub=core_check is not None,
        streaming_profile=observed_runtime is not None and observed_runtime.streaming,
        general_gguf_profile=observed_runtime is not None and observed_runtime.general_gguf,
        gguf_profile_store=gguf_profile_store,
        gguf_profile_issues=gguf_profile_issues,
    )

    exit_code = [0]

    def _on_shutdown_finished(state: object) -> None:
        exit_code[0] = shutdown_exit_code(state)
        app.quit()

    controller.shutdown_finished.connect(_on_shutdown_finished)

    window.show()
    if auto_start:
        QTimer.singleShot(0, window, window._on_start)
    try:
        app.exec()
    finally:
        if private_lock is not None:
            private_lock.unlock()
    return exit_code[0]


if __name__ == "__main__":
    raise SystemExit(main())
