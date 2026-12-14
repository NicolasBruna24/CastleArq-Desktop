"""Validate clean installation from PyPI, X11 graphical launch, Core 0.10.0, empty Biblioteca, public GGUF panel, SQLite history, and data-preserving uninstall."""
from __future__ import annotations

import ctypes as c
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import traceback
from urllib.request import urlopen

SHIBOKEN_WHL = "shiboken6-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl"
SHIBOKEN_SHA = "3bde565bb0890044b5c7f63808adddede5abc241e9395a2bfed61919884d6240"
PYSIDE_WHL = "pyside6_essentials-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl"
PYSIDE_SHA = "16f4b5e41daf49235ae048458243da9efe5f3d8040f9cc5aa454ce69893d3bd9"
CORE_WHL_SHA = "15e1098052f267a22981df2b3609958691cc04cdb0169574e717364327f622d7"
BASE_URL = "http://127.0.0.1:8000"


def sha256_file(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def verify_ports_free() -> None:
    for port in (8000, 8080):
        with socket.socket() as conn:
            assert conn.connect_ex(("127.0.0.1", port)) != 0, f"Port {port} is already in use"


def http_get(path: str):
    try:
        with urlopen(BASE_URL + path, timeout=2) as response:
            return json.load(response)
    except OSError:
        return None


def make_synthetic_gguf(path: Path) -> None:
    def field(value: str) -> bytes:
        raw = value.encode("utf-8")
        return struct.pack("<Q", len(raw)) + raw

    metadata = (
        field("general.architecture") + struct.pack("<I", 8) + field("qwen2")
        + field("qwen2.context_length") + struct.pack("<II", 4, 8192)
        + field("tokenizer.chat_template") + struct.pack("<I", 8) + field("{{ 'fixture' }}")
    )
    path.write_bytes(b"GGUF" + struct.pack("<IQQ", 3, 0, 3) + metadata + bytes(1024))


def run_worker_menu(out_dir: Path, profile: Path) -> int:
    from PySide6.QtGui import QGuiApplication, QIcon
    from PySide6.QtTest import QTest

    data = profile / ".local/share/castlearq-desktop"
    app = data / "app"
    exe = profile / ".local/bin/castlearq-desktop"
    entry = data.parent / "applications/castlearq-desktop.desktop"
    store = data / "models"
    conf = profile / ".config/castlearq-desktop"
    prefs = conf / "CastleArq/CastleArq Desktop.conf"

    def wait(predicate, label: str, timeout: float = 30.0):
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            res = predicate()
            if res:
                return res
            QTest.qWait(80)
        raise TimeoutError(label)

    def find_window():
        tree = subprocess.check_output(["xwininfo", "-root", "-tree"], text=True, timeout=5)
        for match in re.finditer(r'(0x[0-9a-f]+) "CastleArq Desktop"', tree):
            wid = match[1]
            props = subprocess.run(["xprop", "-id", wid, "_NET_WM_PID"], text=True, capture_output=True, timeout=5)
            if pid_m := re.search(r"= (\d+)", props.stdout):
                cmdline = Path(f"/proc/{pid_m[1]}/cmdline")
                if cmdline.exists() and str(app).encode() in cmdline.read_bytes():
                    return wid, int(pid_m[1])
        return None

    def close_window(wid: str, *, via_wm: bool = False) -> None:
        class ClientMessage(c.Structure):
            _fields_ = [
                ("type", c.c_int), ("serial", c.c_ulong), ("send_event", c.c_int),
                ("display", c.c_void_p), ("window", c.c_ulong), ("message_type", c.c_ulong),
                ("format", c.c_int), ("data", c.c_long * 5),
            ]

        x11 = c.CDLL("libX11.so.6")
        x11.XOpenDisplay.argtypes = [c.c_char_p]
        x11.XOpenDisplay.restype = c.c_void_p
        x11.XInternAtom.argtypes = [c.c_void_p, c.c_char_p, c.c_int]
        x11.XInternAtom.restype = c.c_ulong
        x11.XSendEvent.argtypes = [c.c_void_p, c.c_ulong, c.c_int, c.c_long, c.c_void_p]
        x11.XSync.argtypes = [c.c_void_p, c.c_int]
        x11.XCloseDisplay.argtypes = [c.c_void_p]
        x11.XDefaultRootWindow.argtypes = [c.c_void_p]
        x11.XDefaultRootWindow.restype = c.c_ulong
        display = x11.XOpenDisplay(None)
        assert display
        try:
            atom = lambda name: x11.XInternAtom(display, name, 0)
            event = ClientMessage(
                33, 0, 1, display, int(wid, 16), atom(b"WM_PROTOCOLS"), 32,
                (c.c_long * 5)(atom(b"WM_DELETE_WINDOW"), 0, 0, 0, 0),
            )
            if via_wm:
                event.message_type = atom(b"_NET_CLOSE_WINDOW")
                event.data[0], event.data[1] = 0, 2
                assert x11.XSendEvent(display, x11.XDefaultRootWindow(display), 0, (1 << 19) | (1 << 20), c.byref(event))
            else:
                assert x11.XSendEvent(display, int(wid, 16), 0, 0, c.byref(event))
            x11.XSync(display, 0)
        finally:
            x11.XCloseDisplay(display)

    def graceful_close() -> None:
        current = find_window()
        if current is None:
            return
        close_window(current[0], via_wm=True)
        QTest.qWait(900)
        if current := find_window():
            close_window(current[0])
        wait(lambda: find_window() is None, "Cierre de la ventana X11", timeout=15)

    def find_core_pid():
        match = str(app / "core-env/bin/python").encode()
        for path in Path("/proc").glob("[0-9]*/cmdline"):
            try:
                command = path.read_bytes().split(b"\0")
                if command and command[0] == match and b"serve" in command:
                    return int(path.parent.name)
            except OSError:
                continue
        return None

    def verify_independent(pid: int) -> None:
        proc = Path(f"/proc/{pid}")
        private_home = os.environ.get("CASTLEARQ_VALIDATION_PREVIOUS_HOME")
        private_markers = (os.fsencode(private_home).lower(),) if private_home else ()
        for filename in ("cmdline", "environ", "maps"):
            raw = (proc / filename).read_bytes().lower()
            for marker in (
                b".codex/visualizations",
                b"ai-playground",
                b"origen-modelos",
                b"almacen-acreditado",
            ) + private_markers:
                assert marker not in raw, (pid, filename, marker)

    qt = QGuiApplication([])
    assert qt.platformName() == "xcb"
    verify_ports_free()
    subprocess.run(["desktop-file-validate", str(entry)], check=True, timeout=10)
    icon_entry = next(line[5:] for line in entry.read_text(encoding="utf-8").splitlines() if line.startswith("Icon="))
    assert not QIcon(icon_entry).pixmap(64, 64).isNull()
    assert list(store.iterdir()) == []

    subprocess.run(["gio", "launch", str(entry)], check=True, timeout=15)
    wid, pid = wait(find_window, "Ventana X11 desde acceso .desktop")
    child = None
    try:
        health = wait(lambda: http_get("/health"), "Core /health")
        assert health == {"status": "ok", "version": "0.10.0"}, health
        child = wait(find_core_pid, "Proceso privado Core 0.10.0")
        assert wait(lambda: http_get("/v1/artifacts"), "Inventario inicial")["artifacts"] == []
        for proc_id in (pid, child):
            verify_independent(proc_id)
        assert subprocess.run([str(exe)], timeout=8).returncode == 75
        assert subprocess.run([str(exe), "--desinstalar"], timeout=8).returncode == 75
        proc_env = dict(
            item.split("=", 1)
            for item in Path(f"/proc/{pid}/environ").read_text(encoding="utf-8", errors="surrogateescape").split("\0")
            if "=" in item
        )
    finally:
        graceful_close()
        wait(lambda: not Path(f"/proc/{pid}").exists(), "Terminación de Desktop")
        if child:
            wait(lambda: not Path(f"/proc/{child}").exists(), "Terminación de Core")
        verify_ports_free()

    # Run deep X11 UI inspection in a clean subprocess inheriting the exact launcher environment
    subprocess.run(
        [str(app / "desktop-env/bin/python"), "-I", "-B", str(Path(__file__).resolve()), "--worker", "inspect", str(out_dir), str(profile)],
        env=proc_env,
        check=True,
        timeout=95,
    )

    # Verify persistence on reopen via launcher
    prefs_before = prefs.read_bytes() if prefs.exists() else None
    with subprocess.Popen([str(exe)]) as launcher:
        wid, pid = wait(find_window, "Reapertura desde lanzador")
        child = None
        try:
            child = wait(find_core_pid, "Core reabierto")
            inventory = wait(lambda: http_get("/v1/artifacts"), "Inventario reabierto")
            assert len(inventory["artifacts"]) == 1
        finally:
            graceful_close()
            assert launcher.wait(timeout=20) == 0
            if child:
                wait(lambda: not Path(f"/proc/{child}").exists(), "Cierre Core reabierto")
    assert prefs_before == (prefs.read_bytes() if prefs.exists() else None)
    verify_ports_free()

    # Verify clean uninstall preserving user data byte-for-byte
    settings_toml = conf / "castlearq/config.toml"
    sqlite_db = data / "datos/castlearq-desktop/conversations.sqlite3"
    user_files = [
        settings_toml,
        sqlite_db,
        *[p for p in store.rglob("*") if p.is_file()],
    ]
    assert sqlite_db.is_file() and settings_toml.is_file() and len(user_files) >= 4, user_files
    hashes_before = {str(p.relative_to(profile)): sha256_file(p) for p in user_files}

    uninst = subprocess.run([str(exe), "--desinstalar"], capture_output=True, text=True, timeout=30)
    assert uninst.returncode == 0, uninst.stderr
    journal = data / ".instalador-castlearq-v1.json"
    assert not any(p.exists() for p in (app, journal, exe, entry))
    hashes_after = {str(p.relative_to(profile)): sha256_file(p) for p in user_files}
    assert hashes_after == hashes_before

    menu_report = {
        "xcb": True,
        "access": "gio launch",
        "desktop_file_validate": "PASS",
        "icon_rendered": True,
        "core_health": health,
        "initial_artifacts": 0,
        "duplicate_instance_exit_code": 75,
        "active_uninstall_exit_code": 75,
        "reopen_persisted_artifacts": 1,
        "no_residual_processes": True,
        "ports_8000_8080_free": True,
        "process_path_independence": True,
        "uninstall_preserving_data": "PASS",
        "preserved_user_files_count": len(hashes_after),
    }
    (out_dir / "gui-menu.json").write_text(json.dumps(menu_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


def run_worker_inspect(out_dir: Path, profile: Path) -> int:
    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from castlearq_desktop import app as desktop_app
    from castlearq_desktop.storage.conversation_store import ConversationStore
    from castlearq_desktop.ui.main_window import MainWindow
    from castlearq_desktop.ui.shell import CHAT, HOME, HUB, LIBRARY, RUNTIME

    store_dir = profile / ".local/share/castlearq-desktop/models"
    report: dict = {"post_requests": []}

    def wait(predicate, label: str, timeout: float = 28.0):
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            res = predicate()
            if res:
                return res
            QTest.qWait(80)
        raise TimeoutError(label)

    def create(**kwargs):
        gui = MainWindow(**kwargs)
        gui.resize(1280, 860)
        controller = gui._controller
        client = gui._chat_service._client
        transport = client._transport

        def forbid_inference_post(method, path, *args, **kw):
            if method == "POST":
                report["post_requests"].append(path)
                raise AssertionError(f"Unexpected POST request: {path}")
            return transport(method, path, *args, **kw)

        client._transport = forbid_inference_post
        controller.shutdown_finished.connect(lambda state: report.update(shutdown=state.value))

        def capture(filename: str) -> None:
            QTest.qWait(180)
            assert gui.grab().save(str(out_dir / filename)), f"Failed to capture {filename}"

        def observe() -> None:
            try:
                assert QApplication.platformName() == "xcb"
                wait(gui._core_is_ready, "Core 0.10.0 listo")
                assert controller.private_core_listener_owned
                report["core_pid"] = controller.pid
                report["core_version"] = controller.installed_core_version

                # 1. Inicio (HOME)
                gui._sidebar.setCurrentRow(HOME)
                capture("01-inicio-x11.png")

                # 2. Biblioteca inicialmente vacía (LIBRARY)
                gui._sidebar.setCurrentRow(LIBRARY)
                lib = gui._local_library
                wait(lambda: lib._store and gui._http_artifacts_ready, "Biblioteca vacía")
                assert lib._store.path == str(store_dir)
                assert len(lib.artifacts) == 0
                report["initial_library_empty"] = True
                report["store_path"] = lib._store.path
                capture("02-biblioteca-vacia-x11.png")

                # 3. Model Hub (HUB)
                gui._sidebar.setCurrentRow(HUB)
                assert gui._stacked.currentWidget() is gui._model_hub
                capture("03-model-hub-x11.png")

                # 4. Hardware y runtimes + Panel público Chat GGUF general (Vulkan)
                gui._sidebar.setCurrentRow(RUNTIME)
                wait(lambda: {"runtime", "detect", "openvino"} <= gui._system_reports.keys(), "Sondas de sistema")
                sys_rep = gui._system_reports.copy()
                assert sys_rep["detect"]["cpu"]
                assert sys_rep["openvino"]["installed"] is False
                panel = getattr(gui, "_gguf_panel", None)
                assert panel is not None, "Falta GgufProfilePanel en Hardware y runtimes"
                initial_panel_status = panel.status.text()
                assert initial_panel_status == "Sin configurar", initial_panel_status
                assert panel.detect.isEnabled()
                assert not panel.save.isEnabled()
                assert not panel.activation.isEnabled()
                panel.detect.click()
                wait(
                    lambda: "llama.cpp" in panel.issues.text(),
                    "Respuesta de sonda pública GGUF sin runtime instalado",
                )
                gui._hardware_page.ensureWidgetVisible(panel)
                report["gguf_public_panel"] = {
                    "present": True,
                    "initial_status": initial_panel_status,
                    "detect_button_enabled": True,
                    "save_initially_disabled": not panel.save.isEnabled(),
                    "activation_initially_disabled": not panel.activation.isEnabled(),
                    "probe_issue_without_runtime": panel.issues.text(),
                }
                capture("04-panel-gguf-publico-x11.png")

                # 5. Importación local GGUF sintética (verifica corrección de Biblioteca)
                synth_gguf = profile / "fixture-sintetico.gguf"
                make_synthetic_gguf(synth_gguf)
                gui._sidebar.setCurrentRow(LIBRARY)
                wait(
                    lambda: not gui._artifact_library_service.is_busy and not gui._local_library_service.is_busy,
                    "Biblioteca en reposo previo a importar",
                )
                gui._import_local_gguf(str(synth_gguf))
                wait(lambda: gui._import_process is None, "Importador GGUF finalizado")
                wait(lambda: len(lib.artifacts) == 1, "Biblioteca actualizada tras importación")
                report["synthetic_import_visible_count"] = len(lib.artifacts)
                capture("05-biblioteca-importacion-sintetica-x11.png")

                # 6. Historial SQLite y vista de Chat
                history = ConversationStore.for_desktop()
                assert history.list_conversations() == []
                history.save_conversation(
                    "validacion-qt-pypi",
                    [
                        {"role": "user", "content": "Comprobación sintética de historial"},
                        {"role": "assistant", "content": "Persistencia SQLite verificada sin inferencia"},
                    ],
                )
                reloaded = ConversationStore.for_desktop().load_conversation("validacion-qt-pypi")
                assert len(reloaded) == 2 and reloaded[0]["content"] == "Comprobación sintética de historial"
                gui._sidebar.setCurrentRow(CHAT)
                gui._chat_view.history_panel.refresh()
                wait(lambda: gui._chat_view.history_panel.entries.count() == 1, "Entrada en panel de historial")
                gui._chat_view.history_panel.entries.setCurrentRow(0)
                QTest.qWait(250)
                report["history"] = {
                    "database_path": history.database_path,
                    "saved_messages": len(reloaded),
                    "ui_entries_count": gui._chat_view.history_panel.entries.count(),
                }
                capture("06-chat-historial-x11.png")
            except Exception:
                report["error"] = traceback.format_exc()
            finally:
                gui.close()

        QTimer.singleShot(150, gui, observe)
        return gui

    desktop_app.MainWindow = create
    report["exit_code"] = desktop_app.main([])
    (out_dir / "gui-x11-reporte.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    assert not report.get("error"), report.get("error")
    assert report["post_requests"] == []
    assert report["exit_code"] == 0
    assert report.get("shutdown") == "stopped"
    assert not Path(f"/proc/{report['core_pid']}").exists()
    verify_ports_free()
    return 0


def main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] == "--worker":
        mode = sys.argv[2]
        out_dir = Path(sys.argv[3]).resolve()
        profile = Path(sys.argv[4]).resolve()
        if mode == "menu":
            return run_worker_menu(out_dir, profile)
        if mode == "inspect":
            return run_worker_inspect(out_dir, profile)
        raise ValueError(f"Unknown worker mode: {mode}")

    if len(sys.argv) < 3:
        print("Uso: validar_x11_limpio.py <paquete.tar.gz> <dir_evidencias> [dir_guardar_wheels]", file=sys.stderr)
        return 2

    tarball = Path(sys.argv[1]).resolve()
    evidence_dir = Path(sys.argv[2]).resolve()
    save_wheels_dir = Path(sys.argv[3]).resolve() if len(sys.argv) >= 4 else None
    evidence_dir.mkdir(parents=True, exist_ok=True)
    verify_ports_free()

    display = os.environ.get("DISPLAY")
    xauth_src = os.environ.get("XAUTHORITY")
    if not display:
        raise RuntimeError("Se requiere DISPLAY X11 activo para la validación gráfica.")

    work = Path(tempfile.mkdtemp(prefix="castlearq-qt-pypi-x11-"))
    try:
        extract_dir = work / "extract"
        extract_dir.mkdir()
        with tarfile.open(tarball, "r:gz") as tf:
            tf.extractall(extract_dir, filter="data")
        pkg_dir = extract_dir / tarball.name.removesuffix(".tar.gz")
        subprocess.run(["sha256sum", "--check", "--strict", "SHA256SUMS"], cwd=str(pkg_dir), check=True, timeout=15)

        profile = work / "perfil limpio"
        profile.mkdir()
        xauth_dst = profile / ".Xauthority"
        if xauth_src and Path(xauth_src).is_file():
            shutil.copyfile(xauth_src, xauth_dst)
            xauth_dst.chmod(0o600)

        clean_env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(profile),
            "DISPLAY": display,
            "XAUTHORITY": str(xauth_dst) if xauth_dst.is_file() else "",
            "QT_QPA_PLATFORM": "xcb",
            "LANG": "C.UTF-8",
        }
        if not clean_env["XAUTHORITY"]:
            del clean_env["XAUTHORITY"]

        # 1. Live clean installation fetching shiboken6 6.12.0 & PySide6-Essentials 6.12.0 directly from PyPI
        t0 = time.monotonic()
        inst = subprocess.run(
            ["bash", str(pkg_dir / "install.sh")],
            cwd=str(profile),
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=200,
        )
        elapsed = round(time.monotonic() - t0, 2)
        (evidence_dir / "instalacion-limpia-pypi.log").write_text(
            f"# exit_code={inst.returncode} elapsed_seconds={elapsed}\n" + inst.stdout + inst.stderr,
            encoding="utf-8",
        )
        if inst.returncode != 0:
            raise RuntimeError(f"Falló install.sh desde PyPI ({inst.returncode}):\n{inst.stdout}\n{inst.stderr}")

        qt_cache = profile / ".cache/castlearq-desktop/qt-wheels"
        assert sha256_file(qt_cache / SHIBOKEN_WHL) == SHIBOKEN_SHA
        assert sha256_file(qt_cache / PYSIDE_WHL) == PYSIDE_SHA
        app = profile / ".local/share/castlearq-desktop/app"
        assert json.loads((app / "core-pin.json").read_text())["wheel_sha256"] == CORE_WHL_SHA
        # Ensure zero Qt files exist in core-env
        core_site = app / "core-env/lib/python3.14/site-packages"
        assert not any("pyside" in p.name.lower() or "shiboken" in p.name.lower() for p in core_site.iterdir())

        if save_wheels_dir is not None:
            save_wheels_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(qt_cache / SHIBOKEN_WHL, save_wheels_dir / SHIBOKEN_WHL)
            shutil.copyfile(qt_cache / PYSIDE_WHL, save_wheels_dir / PYSIDE_WHL)

        # 2. Run isolated D-Bus + X11 session validation with the newly installed desktop-env Python
        worker_copy = work / "validar_worker.py"
        shutil.copyfile(Path(__file__).resolve(), worker_copy)
        subprocess.run(
            [
                "dbus-run-session",
                "--",
                str(app / "desktop-env/bin/python"),
                "-I",
                "-B",
                str(worker_copy),
                "--worker",
                "menu",
                str(evidence_dir),
                str(profile),
            ],
            cwd=str(profile),
            env=clean_env,
            check=True,
            timeout=160,
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print("Instalación limpia desde PyPI, ciclo gráfico X11, panel público GGUF, historial y desinstalación: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
