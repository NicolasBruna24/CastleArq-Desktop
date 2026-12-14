"""Focused security, network-error, interruption-recovery, Core-seal, and data-retention tests for CastleArq Desktop installer."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import Request

SHIBOKEN_WHL = "shiboken6-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl"
SHIBOKEN_SHA = "3bde565bb0890044b5c7f63808adddede5abc241e9395a2bfed61919884d6240"
PYSIDE_WHL = "pyside6_essentials-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl"
PYSIDE_SHA = "16f4b5e41daf49235ae048458243da9efe5f3d8040f9cc5aa454ce69893d3bd9"
CORE_WHL_SHA = "15e1098052f267a22981df2b3609958691cc04cdb0169574e717364327f622d7"


def sha256_file(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def load_install_module(install_py: Path):
    spec = importlib.util.spec_from_file_location("castlearq_install_mod", install_py)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_unit_security_contracts(install_py: Path, verified_wheels_dir: Path) -> dict:
    mod = load_install_module(install_py)
    checks = []

    # 1. Redirect allowlist rejects non-HTTPS and unauthorized hosts
    handler = mod._StrictPyPIRedirectHandler()
    req = Request("https://pypi.org/pypi/shiboken6/6.12.0/json")
    for bad_url in (
        "http://files.pythonhosted.org/packages/shiboken6.whl",
        "https://evil.example.org/packages/shiboken6.whl",
    ):
        try:
            handler.redirect_request(req, None, 302, "Found", {}, bad_url)
        except ValueError:
            checks.append({"redirect_rejected": bad_url, "status": "PASS"})
        else:
            raise AssertionError(f"Expected redirect rejection for {bad_url}")

    # 2. Metadata validation rejects yanked releases, unexpected versions, or altered remote SHA-256
    class FakeResponse(io.BytesIO):
        status = 200
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            self.close()

    class FakeOpener:
        def __init__(self, payload: dict):
            self._raw = json.dumps(payload).encode("utf-8")
        def open(self, request, timeout=None):
            return FakeResponse(self._raw)

    shib_spec = mod.QT_WHEELS[0]
    for reason, payload in (
        (
            "unexpected_version",
            {"info": {"version": "6.12.1"}, "urls": []},
        ),
        (
            "yanked_artifact",
            {
                "info": {"version": "6.12.0"},
                "urls": [{
                    "filename": SHIBOKEN_WHL,
                    "url": f"https://files.pythonhosted.org/packages/test/{SHIBOKEN_WHL}",
                    "digests": {"sha256": SHIBOKEN_SHA},
                    "size": shib_spec["size"],
                    "yanked": True,
                }],
            },
        ),
        (
            "remote_hash_mismatch",
            {
                "info": {"version": "6.12.0"},
                "urls": [{
                    "filename": SHIBOKEN_WHL,
                    "url": f"https://files.pythonhosted.org/packages/test/{SHIBOKEN_WHL}",
                    "digests": {"sha256": "0" * 64},
                    "size": shib_spec["size"],
                    "yanked": False,
                }],
            },
        ),
        (
            "untrusted_download_host",
            {
                "info": {"version": "6.12.0"},
                "urls": [{
                    "filename": SHIBOKEN_WHL,
                    "url": f"https://mirror.example.com/packages/{SHIBOKEN_WHL}",
                    "digests": {"sha256": SHIBOKEN_SHA},
                    "size": shib_spec["size"],
                    "yanked": False,
                }],
            },
        ),
    ):
        try:
            mod.resolve_pypi_artifact(FakeOpener(payload), shib_spec)
        except ValueError:
            checks.append({"metadata_guard": reason, "status": "PASS"})
        else:
            raise AssertionError(f"Expected metadata rejection for {reason}")

    # 3. Symlinked wheel file is rejected even if target has valid hash
    with tempfile.TemporaryDirectory() as tmp:
        sym = Path(tmp) / SHIBOKEN_WHL
        sym.symlink_to(verified_wheels_dir / SHIBOKEN_WHL)
        try:
            mod.validate_qt_wheel_file(sym, shib_spec)
        except ValueError:
            checks.append({"symlink_wheel_rejected": True, "status": "PASS"})
        else:
            raise AssertionError("Expected symlinked wheel rejection")

    return {"unit_checks_count": len(checks), "checks": checks, "status": "PASS"}


def make_xdg_env(root: Path) -> dict[str, str]:
    xdg = {
        "HOME": str(root / "home"),
        "XDG_DATA_HOME": str(root / "data alternativo"),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_STATE_HOME": str(root / "state"),
        "XDG_CACHE_HOME": str(root / "cache"),
        "XDG_BIN_HOME": str(root / "bin alternativo"),
    }
    Path(xdg["HOME"]).mkdir(parents=True, exist_ok=True)
    # setup-python puede instalar CPython fuera del PATH del sistema.
    python_bin = str(Path(sys.executable).parent)
    return {"PATH": os.pathsep.join((python_bin, os.defpath)), "LANG": "C.UTF-8", **xdg}


def run_cmd(cmd: list[str], *, cwd: Path, env: dict[str, str], expected: int, timeout: int = 120) -> tuple[str, str]:
    proc = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != expected:
        raise AssertionError(
            f"Command {cmd} returned {proc.returncode} (expected {expected}).\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc.stdout, proc.stderr


def main() -> int:
    if len(sys.argv) < 4:
        print("Uso: probar_instalador.py <dir_paquete> <dir_wheels_verificados> <salida.json>", file=sys.stderr)
        return 2
    package_dir = Path(sys.argv[1]).resolve()
    verified_wheels = Path(sys.argv[2]).resolve()
    out_json = Path(sys.argv[3]).resolve()

    assert sha256_file(verified_wheels / SHIBOKEN_WHL) == SHIBOKEN_SHA
    assert sha256_file(verified_wheels / PYSIDE_WHL) == PYSIDE_SHA

    results: dict = {"cases": []}
    results["unit_security"] = test_unit_security_contracts(package_dir / "packaging/install.py", verified_wheels)

    work_root = Path(tempfile.mkdtemp(prefix="castlearq-qt-inst-test-"))
    try:
        install_cmd = ["bash", str(package_dir / "install.sh")]

        # Case 1: Reject tampered wheel (1-byte bitflip in shiboken6 and in PySide6-Essentials)
        for target_whl in (SHIBOKEN_WHL, PYSIDE_WHL):
            case_dir = work_root / f"tampered-{target_whl}"
            bad_wheels = case_dir / "wheels"
            bad_wheels.mkdir(parents=True)
            for name in (SHIBOKEN_WHL, PYSIDE_WHL):
                shutil.copyfile(verified_wheels / name, bad_wheels / name)
            data = bytearray((bad_wheels / target_whl).read_bytes())
            data[len(data) // 2] ^= 0xFF
            (bad_wheels / target_whl).write_bytes(bytes(data))
            env = make_xdg_env(case_dir)
            _, err = run_cmd([*install_cmd, "--qt-wheels-dir", str(bad_wheels)], cwd=case_dir, env=env, expected=1, timeout=30)
            assert "SHA-256 inválido" in err, err
            assert not (Path(env["XDG_BIN_HOME"]) / "castlearq-desktop").exists()
            results["cases"].append({"case": f"rechazo_hash_alterado_{target_whl}", "status": "PASS", "stderr": err.strip()})

        # Case 2: Reject newer unapproved version (6.12.1) and incompatible platform wheel (aarch64)
        for bogus_name in (
            "pyside6_essentials-6.12.1-cp310-abi3-manylinux_2_34_x86_64.whl",
            "shiboken6-6.12.0-cp310-abi3-manylinux_2_34_aarch64.whl",
        ):
            case_dir = work_root / f"unapproved-{bogus_name}"
            bad_wheels = case_dir / "wheels"
            bad_wheels.mkdir(parents=True)
            shutil.copyfile(verified_wheels / SHIBOKEN_WHL, bad_wheels / SHIBOKEN_WHL)
            shutil.copyfile(verified_wheels / PYSIDE_WHL, bad_wheels / PYSIDE_WHL)
            (bad_wheels / bogus_name).write_bytes(b"unapproved")
            env = make_xdg_env(case_dir)
            _, err = run_cmd([*install_cmd, "--qt-wheels-dir", str(bad_wheels)], cwd=case_dir, env=env, expected=1, timeout=30)
            assert "no autorizados o de versión/plataforma incompatible" in err, err
            results["cases"].append({"case": f"rechazo_artefacto_no_autorizado_{bogus_name}", "status": "PASS", "stderr": err.strip()})

        # Case 3 & 4: Network outage handling (--unshare-net) + clean recovery on retry
        net_dir = work_root / "net-outage-recovery"
        net_env = make_xdg_env(net_dir)
        # Also place a tampered cached file in qt-wheels to prove corrupt cache is discarded and not trusted!
        qt_cache = Path(net_env["XDG_CACHE_HOME"]) / "castlearq-desktop/qt-wheels"
        qt_cache.mkdir(parents=True)
        (qt_cache / SHIBOKEN_WHL).write_bytes(b"corrupted-cache")
        bwrap_cmd = [
            "bwrap",
            "--ro-bind", "/", "/",
            "--dev", "/dev",
            "--proc", "/proc",
            "--bind", str(net_dir), str(net_dir),
            "--unshare-net",
            "--die-with-parent",
            *install_cmd,
        ]
        _, net_err = run_cmd(bwrap_cmd, cwd=net_dir, env=net_env, expected=1, timeout=30)
        assert "Error de red al comprobar disponibilidad de shiboken6 6.12.0 en PyPI" in net_err, net_err
        assert not (qt_cache / SHIBOKEN_WHL).exists(), "Corrupt cached wheel should have been purged"
        net_journal = Path(net_env["XDG_DATA_HOME"]) / "castlearq-desktop/.instalador-castlearq-v1.json"
        assert json.loads(net_journal.read_text())["status"] == "pending"
        assert not (Path(net_env["XDG_BIN_HOME"]) / "castlearq-desktop").exists()
        results["cases"].append({"case": "gestion_error_red_y_descarte_cache_corrupta", "status": "PASS", "stderr": net_err.strip()})

        # Populate verified cache (simulating restored network download) and recover offline inside --unshare-net!
        for name in (SHIBOKEN_WHL, PYSIDE_WHL):
            shutil.copyfile(verified_wheels / name, qt_cache / name)
        rec_out, _ = run_cmd(bwrap_cmd, cwd=net_dir, env=net_env, expected=0, timeout=120)
        assert "Reutilizado wheel verificado en caché" in rec_out
        assert json.loads(net_journal.read_text())["status"] == "active"
        results["cases"].append({"case": "recuperacion_tras_fallo_de_red", "status": "PASS"})

        # Case 5: Reject altered/recompressed llama.cpp archive if historical non-official archive exists
        hist_override = os.environ.get("CASTLEARQ_LLAMA_HIST_ARCHIVE")
        hist_llama = Path(hist_override) if hist_override else None
        fake_llama = work_root / "fake-llama.tar.gz"
        if hist_llama is not None and hist_llama.is_file():
            llama_candidate = hist_llama
        else:
            fake_llama.write_bytes(b"not-official-llama-tarball")
            llama_candidate = fake_llama
        llama_dir = work_root / "bad-llama"
        llama_env = make_xdg_env(llama_dir)
        _, llama_err = run_cmd(
            [*install_cmd, "--qt-wheels-dir", str(verified_wheels), "--llama-archive", str(llama_candidate)],
            cwd=llama_dir, env=llama_env, expected=1, timeout=30,
        )
        assert "SHA-256 oficial de b10666" in llama_err, llama_err
        results["cases"].append({"case": "rechazo_runtime_llama_hash_no_oficial", "status": "PASS", "stderr": llama_err.strip()})

        # Case 6: Full lifecycle — collisions, SIGKILL mid-install recovery, OpenVINO SDK, Core seal tamper detection,
        # uninstall preserving ModelStore + SQLite history + config.toml, and clean base re-installation.
        life_dir = work_root / "lifecycle"
        life_env = make_xdg_env(life_dir)
        app = Path(life_env["XDG_DATA_HOME"]) / "castlearq-desktop/app"
        journal = app.parent / ".instalador-castlearq-v1.json"
        settings = Path(life_env["XDG_CONFIG_HOME"]) / "castlearq-desktop/castlearq/config.toml"
        gguf_cfg = Path(life_env["XDG_CONFIG_HOME"]) / "castlearq-desktop/gguf-vulkan-profile.json"
        executable = Path(life_env["XDG_BIN_HOME"]) / "castlearq-desktop"
        desktop_entry = Path(life_env["XDG_DATA_HOME"]) / "applications/castlearq-desktop.desktop"
        custom_store = life_dir / "ModelStore elegido"

        # 6a. Foreign file collision rejection
        executable.parent.mkdir(parents=True, exist_ok=True)
        executable.write_text("acceso ajeno\n", encoding="utf-8")
        run_cmd([*install_cmd, "--qt-wheels-dir", str(verified_wheels)], cwd=life_dir, env=life_env, expected=1, timeout=30)
        assert executable.read_text(encoding="utf-8") == "acceso ajeno\n" and not journal.exists()
        executable.unlink()

        app.mkdir(parents=True)
        sentinel = app / "centinela"
        sentinel.write_text("instalación ajena\n", encoding="utf-8")
        run_cmd([*install_cmd, "--uninstall"], cwd=life_dir, env=life_env, expected=1, timeout=30)
        assert sentinel.read_text(encoding="utf-8") == "instalación ajena\n"
        sentinel.unlink()
        app.rmdir()
        results["cases"].append({"case": "proteccion_colisiones_rutas_ajenas", "status": "PASS"})

        # 6b. Pre-existing config.toml + SIGKILL interruption during venv build + recovery with --openvino
        settings.parent.mkdir(parents=True, exist_ok=True)
        config_content = f"# Preferencia previa\n[models]\ndirectory = {json.dumps(str(custom_store))}\n"
        settings.write_text(config_content, encoding="utf-8")
        ov_opts = ["--openvino", "--qt-wheels-dir", str(verified_wheels)]
        with (life_dir / "sigkill.log").open("w") as log_fh:
            proc = subprocess.Popen(
                [*install_cmd, *ov_opts],
                cwd=str(life_dir),
                env=life_env,
                stdout=log_fh,
                stderr=log_fh,
                start_new_session=True,
            )
            deadline = time.monotonic() + 45
            while not (app / "desktop-env/pyvenv.cfg").exists():
                if proc.poll() is not None or time.monotonic() > deadline:
                    raise AssertionError("El instalador terminó o expiró antes del punto de interrupción SIGKILL")
                time.sleep(0.025)
            os.killpg(proc.pid, signal.SIGKILL)
            assert proc.wait(timeout=10) == -signal.SIGKILL

        assert json.loads(journal.read_text())["status"] == "pending"
        assert not executable.exists()
        run_cmd([*install_cmd, *ov_opts], cwd=life_dir, env=life_env, expected=0, timeout=120)
        run_cmd([*install_cmd, *ov_opts], cwd=life_dir, env=life_env, expected=0, timeout=60)  # idempotency
        assert settings.read_text(encoding="utf-8") == config_content
        store_out, _ = run_cmd([str(executable), "--store-info"], cwd=life_dir, env=life_env, expected=0, timeout=30)
        assert json.loads(store_out)["payload"]["path"] == str(custom_store)
        results["cases"].append({"case": "interrupcion_sigkill_recuperacion_e_idempotencia", "status": "PASS"})

        # 6c. Verify OpenVINO runtime in core-env & intact Core seal (and tamper rejection)
        core_py = app / "core-env/bin/python"
        sub_env = {**life_env, "XDG_DATA_HOME": str(app.parent / "datos"), "OPENVINO_TELEMETRY_DISABLED": "1"}
        ov_probe = (
            "import json\n"
            "from dataclasses import asdict\n"
            "from castlearq.openvino_compatibility import _detect_openvino_runtime\n"
            "rep = asdict(_detect_openvino_runtime())\n"
            "assert rep['available'] and rep['genai_available'], rep\n"
            "print(json.dumps(rep))\n"
        )
        ov_out, _ = run_cmd([str(core_py), "-I", "-B", "-c", ov_probe], cwd=life_dir, env=sub_env, expected=0, timeout=30)
        ov_report = json.loads(ov_out)
        assert json.loads((app / "core-pin.json").read_text())["wheel_sha256"] == CORE_WHL_SHA

        # Confirm desktop-env is NOT sealed (user LGPLv3 replaceability preserved), whereas core-env IS sealed!
        desktop_marker = app / "desktop-env/lib/python3.14/site-packages/lgpl_user_note.txt"
        desktop_marker.write_text("Sustitución dinámica permitida en desktop-env\n", encoding="utf-8")
        try:
            run_cmd([*install_cmd, *ov_opts], cwd=life_dir, env=life_env, expected=0, timeout=30)
        finally:
            desktop_marker.unlink(missing_ok=True)

        core_tamper = app / "core-env/lib/python3.14/site-packages/castlearq/extra-tamper.txt"
        core_tamper.write_text("Alteración sintética\n", encoding="utf-8")
        try:
            run_cmd([*install_cmd, *ov_opts], cwd=life_dir, env=life_env, expected=1, timeout=30)
        finally:
            core_tamper.unlink(missing_ok=True)
        run_cmd([*install_cmd, *ov_opts], cwd=life_dir, env=life_env, expected=0, timeout=30)
        results["cases"].append({
            "case": "sello_core_intacto_openvino_y_desktop_env_sustituible_lgpl",
            "status": "PASS",
            "openvino_version": ov_report.get("version"),
        })

        # 6d. Populate synthetic GGUF fixture, SQLite conversation history, and GGUF profile record;
        # then uninstall and verify 100% byte-for-byte preservation + clean base re-installation!
        fixture_gguf = life_dir / "synthetic.gguf"
        def pack_str(s: str) -> bytes:
            raw = s.encode("utf-8")
            return struct.pack("<Q", len(raw)) + raw
        fixture_gguf.write_bytes(
            b"GGUF" + struct.pack("<IQQ", 3, 0, 1) + pack_str("general.architecture") + struct.pack("<I", 8) + pack_str("llama")
        )
        run_cmd(
            [str(core_py), "-I", "-B", "-m", "castlearq.main", "import", str(fixture_gguf),
             "--label", "fixture-ciclo", "--model-store", str(custom_store), "--json"],
            cwd=life_dir, env=life_env, expected=0, timeout=30,
        )
        desktop_py = app / "desktop-env/bin/python"
        hist_code = (
            "from castlearq_desktop.storage.conversation_store import ConversationStore\n"
            "st = ConversationStore.for_desktop()\n"
            "cid = st.create_conversation(title='Prueba instalador')\n"
            "st.save_messages(cid, [{'role': 'user', 'content': 'Persistencia verificada'}])\n"
        )
        # Check ConversationStore API dynamically so we support exact methods
        check_hist_code = (
            "from castlearq_desktop.storage.conversation_store import ConversationStore\n"
            "st = ConversationStore.for_desktop()\n"
            "if hasattr(st, 'save_conversation'):\n"
            "    st.save_conversation('fixture', [{'role': 'user', 'content': 'Persistencia verificada'}])\n"
            "else:\n"
            "    cid = st.create_conversation('fixture')\n"
            "    st.append_message(cid, 'user', 'Persistencia verificada')\n"
        )
        run_cmd([str(desktop_py), "-I", "-B", "-c", check_hist_code], cwd=life_dir, env=sub_env, expected=0, timeout=30)
        gguf_cfg.write_text('{"schema":"castlearq.desktop.gguf-vulkan-profile","version":1,"enabled":false}\n', encoding="utf-8")

        tracked_files = [
            settings,
            gguf_cfg,
            *[p for p in custom_store.rglob("*") if p.is_file()],
            *[p for p in Path(sub_env["XDG_DATA_HOME"]).rglob("*.sqlite3") if p.is_file()],
        ]
        assert len(tracked_files) >= 4, tracked_files
        hashes_before = {str(p): sha256_file(p) for p in tracked_files}

        # Reject changing profile without uninstalling first
        run_cmd([*install_cmd, "--qt-wheels-dir", str(verified_wheels)], cwd=life_dir, env=life_env, expected=1, timeout=30)

        # Uninstall via launcher --desinstalar
        run_cmd([str(executable), "--desinstalar"], cwd=life_dir, env=life_env, expected=0, timeout=60)
        assert not any(p.exists() for p in (app, journal, executable, desktop_entry))
        hashes_after_uninstall = {str(p): sha256_file(p) for p in tracked_files}
        assert hashes_after_uninstall == hashes_before

        # Reinstall base profile and verify data remains identical
        run_cmd([*install_cmd, "--qt-wheels-dir", str(verified_wheels)], cwd=life_dir, env=life_env, expected=0, timeout=120)
        assert {str(p): sha256_file(p) for p in tracked_files} == hashes_before
        run_cmd([str(executable), "--desinstalar"], cwd=life_dir, env=life_env, expected=0, timeout=60)
        assert {str(p): sha256_file(p) for p in tracked_files} == hashes_before

        results["cases"].append({
            "case": "desinstalacion_y_reinstalacion_conservando_datos_byte_a_byte",
            "preserved_files_count": len(hashes_before),
            "status": "PASS",
        })
    finally:
        shutil.rmtree(work_root, ignore_errors=True)

    results["total_cases"] = len(results["cases"])
    results["verdict"] = "PASS"
    rendered = json.dumps(results, ensure_ascii=False, indent=2) + "\n"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
