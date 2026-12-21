# SPDX-License-Identifier: Apache-2.0
from dataclasses import replace
from pathlib import Path
import subprocess
from unittest.mock import Mock

import pytest
from castlearq_desktop.core import deb_profile as migration, gguf_profile as gp, deb_transport


@pytest.fixture
def setup(tmp_path, monkeypatch):
    old = "/usr/lib/castlearq-desktop/0.2.0+deb.1-3~ubuntu26.10.1/runtime/llama.cpp"
    folder = tmp_path / "runtime/llama.cpp"
    folder.mkdir(parents=True)
    icd = tmp_path / "intel_icd.json"
    icd.write_text("{}")
    files = {}
    for name in (gp.SERVER_NAME, gp.PLUGIN_NAME):
        path = folder / name
        path.write_bytes(name.encode())
        path.chmod(0o755)
        files["runtime/llama.cpp/"+name] = gp.sha256_file(path)
    pin = {"files": files, "python": str(tmp_path/"core-env/bin/python")}
    profile = gp.GgufVulkanProfile(old+"/llama-server", *files.values(), "Vulkan0", "0000:03:00.0",
                                   str(icd), old, True)
    store = gp.GgufProfileStore(str(tmp_path/"config"))
    store.save(profile)
    monkeypatch.setenv("CASTLEARQ_LLAMA_RUNTIME", str(folder/"llama"))
    monkeypatch.setattr(deb_transport, "enabled", lambda: True)
    monkeypatch.setattr(gp, "_ICD_DIRS", (str(tmp_path),))
    monkeypatch.setattr(migration, "_intel_devices", lambda: [profile.pci_bdf])
    run = Mock(return_value=subprocess.CompletedProcess([], 0))
    monkeypatch.setattr(migration.subprocess, "run", run)
    return profile, store, pin, folder, run


@pytest.mark.parametrize("enabled", [True, False])
def test_update_is_atomic_idempotent_and_preserves_device_and_activation(setup, enabled):
    old, store, pin, folder, run = setup
    store.save(old.with_enabled(enabled))
    result = migration.migrate(store, store.load(), pin)
    assert result == store.load() == replace(old, enabled=enabled, runtime_dir=str(folder),
                                             server_executable=str(folder/"llama-server"))
    assert old.runtime_dir not in Path(store.path).read_text()
    assert migration.migrate(store, result, pin) == result
    assert run.call_count == 1 and result.server_executable in run.call_args.args[0]


@pytest.mark.parametrize("case", ["foreign", "server", "plugin", "icd", "hash", "absent", "changed",
                                  "ambiguous", "incompatible", "timeout", "save"])
def test_no_replacement_on_failure(setup, monkeypatch, case):
    old, store, pin, folder, run = setup
    if case == "foreign":
        old = replace(old, runtime_dir="/tmp/foreign", server_executable="/tmp/foreign/llama-server")
    elif case in ("server", "plugin"):
        (folder/(gp.SERVER_NAME if case=="server" else gp.PLUGIN_NAME)).write_text("changed")
    elif case == "icd":
        old = replace(old, icd_path="/tmp/not-approved")
    elif case == "hash":
        old = replace(old, server_sha256="0"*64)
    elif case == "incompatible":
        run.return_value.returncode = 1
    elif case == "timeout":
        run.side_effect = subprocess.TimeoutExpired("probe", 20)
    elif case != "save":
        devices = {"absent": [], "changed": ["0000:02:00.0"], "ambiguous": [old.pci_bdf, "0000:02:00.0"]}
        monkeypatch.setattr(migration, "_intel_devices", lambda: devices[case])
    store.save(old)
    if case=="save":
        monkeypatch.setattr(store, "save", Mock(side_effect=OSError("full")))
    before = Path(store.path).read_bytes()
    with pytest.raises((ValueError, OSError, subprocess.TimeoutExpired)):
        migration.migrate(store, old, pin)
    assert Path(store.path).read_bytes() == before
    if case not in ("save", "timeout", "incompatible"):
        run.assert_not_called()
