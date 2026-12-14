# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Focused tests for the public GGUF/Vulkan profile module.

Every runtime, device, and ICD fact used here is synthetic: these tests
never load a model, never launch Core, and never treat a fixture as
evidence of physical inference.
"""

from __future__ import annotations

import json
import os
import stat

import pytest

from castlearq_desktop.core import gguf_profile
from castlearq_desktop.core.gguf_profile import (
    GgufDeviceFact,
    GgufProfileStore,
    GgufProfileStoreError,
    GgufVulkanProfile,
    build_observed_server,
    build_profile,
    discover,
    resolve_saved_profile,
    sha256_file,
    validate_profile,
)


def _make_runtime(tmp_path, *, server_bytes=b"server", plugin_bytes=b"plugin"):
    runtime_dir = tmp_path / "llama-b10666"
    runtime_dir.mkdir()
    server = runtime_dir / "llama-server"
    server.write_bytes(server_bytes)
    server.chmod(server.stat().st_mode | stat.S_IXUSR)
    plugin = runtime_dir / "libggml-vulkan.so"
    plugin.write_bytes(plugin_bytes)
    return runtime_dir


def _make_icd(tmp_path, name="radeon.json"):
    icd_dir = tmp_path / "icd"
    icd_dir.mkdir(exist_ok=True)
    manifest = icd_dir / name
    manifest.write_text(json.dumps({"ICD": {"api_version": "1.0.3"}}))
    return str(manifest)


def _device(identifier="Vulkan0", name="GPU sintética", pci_bdf="0000:03:00.0",
            memory=8192, status="verified", backend="Vulkan"):
    identity = None
    if pci_bdf is not None:
        identity = {
            "pci_bdf": pci_bdf,
            "vendor_id": "0x1002",
            "device_id": "0x73bf",
            "status": status,
            "source": "llama-runtime",
        }
    return {
        "identifier": identifier,
        "backend": backend,
        "name": name,
        "physical_identity": identity,
        "memory_total_mib": memory,
    }


def _runtime_payload(executable_path, *, availability="available", version="b10666",
                     devices=(), enumeration_status="available"):
    executable = (
        {"status": "known", "value": str(executable_path)}
        if executable_path is not None else {"status": "unknown"}
    )
    return {
        "runtime": {
            "canonical_id": "llama-b10666",
            "executable_name": {"status": "known", "value": "llama"},
            "executable_path": executable,
            "version": {"status": "known", "value": version},
            "availability": availability,
            "reason": None,
        },
        "capability": {"name": "llama.cpp"},
        "devices": list(devices),
        "device_enumeration_status": enumeration_status,
    }


def _detect_payload(pci_addresses=("0000:03:00.0",)):
    return {
        "cpu": {"model": "sintética", "architecture": "x86_64", "cores": 8},
        "memory": {"total_bytes": 1},
        "gpus": [
            {
                "name": f"GPU {index}",
                "pci_address": (
                    {"status": "known", "value": address}
                    if address else {"status": "unknown"}
                ),
            }
            for index, address in enumerate(pci_addresses)
        ],
        "runtimes": [],
    }


# -- hashing ------------------------------------------------------------------

def test_sha256_file_matches_known_digest(tmp_path):
    target = tmp_path / "bytes.bin"
    target.write_bytes(b"abc")
    assert sha256_file(str(target)) == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )


# -- persistence --------------------------------------------------------------

def _sample_profile(runtime_dir):
    server = runtime_dir / "llama-server"
    plugin = runtime_dir / "libggml-vulkan.so"
    return GgufVulkanProfile(
        server_executable=str(server),
        server_sha256=sha256_file(str(server)),
        plugin_sha256=sha256_file(str(plugin)),
        device="Vulkan0",
        pci_bdf="0000:03:00.0",
        icd_path=str(runtime_dir.parent / "icd.json"),
        runtime_dir=str(runtime_dir),
    )


def test_store_roundtrip_and_reopen(tmp_path, monkeypatch):
    runtime_dir = _make_runtime(tmp_path)
    profile = _sample_profile(runtime_dir)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store = GgufProfileStore.for_desktop()
    assert store.load() is None
    store.save(profile)
    reloaded = GgufProfileStore.for_desktop().load()
    assert reloaded == profile
    assert os.path.exists(store.path)


def test_store_for_desktop_uses_xdg_config_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    store = GgufProfileStore.for_desktop()
    assert store.directory == str(tmp_path / "xdg" / "castlearq-desktop")
    assert os.path.basename(store.path) == "gguf-vulkan-profile.json"


def test_store_file_is_private(tmp_path):
    runtime_dir = _make_runtime(tmp_path)
    profile = _sample_profile(runtime_dir)
    store = GgufProfileStore(str(tmp_path / "cfg"))
    store.save(profile)
    mode = os.stat(store.path).st_mode
    assert stat.S_IMODE(mode) == 0o600


def test_store_corrupt_document_raises_and_does_not_overwrite(tmp_path):
    store = GgufProfileStore(str(tmp_path / "cfg"))
    os.makedirs(store.directory, exist_ok=True)
    with open(store.path, "w", encoding="utf-8") as handle:
        handle.write("{not json")
    with pytest.raises(GgufProfileStoreError):
        store.load()
    with open(store.path, "r", encoding="utf-8") as handle:
        assert handle.read() == "{not json"


def test_store_foreign_schema_raises(tmp_path):
    runtime_dir = _make_runtime(tmp_path)
    store = GgufProfileStore(str(tmp_path / "cfg"))
    store.save(_sample_profile(runtime_dir))
    document = json.loads(open(store.path, encoding="utf-8").read())
    document["schema"] = "otro.esquema"
    with open(store.path, "w", encoding="utf-8") as handle:
        json.dump(document, handle)
    with pytest.raises(GgufProfileStoreError):
        store.load()


def test_profile_from_dict_requires_fields(tmp_path):
    runtime_dir = _make_runtime(tmp_path)
    document = _sample_profile(runtime_dir).to_dict()
    del document["plugin_sha256"]
    with pytest.raises(GgufProfileStoreError):
        GgufVulkanProfile.from_dict(document)
    document = _sample_profile(runtime_dir).to_dict()
    document["server_sha256"] = "no-es-un-hash"
    profile = GgufVulkanProfile.from_dict(document)
    assert profile.server_sha256 == "no-es-un-hash"


def test_store_clear(tmp_path):
    runtime_dir = _make_runtime(tmp_path)
    store = GgufProfileStore(str(tmp_path / "cfg"))
    store.save(_sample_profile(runtime_dir))
    store.clear()
    assert store.load() is None


# -- discovery ----------------------------------------------------------------

def test_discover_runtime_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr(gguf_profile, "discover_system_icds", lambda dirs=(): ())
    payload = _runtime_payload(None, availability="not_found")
    result = discover(payload, _detect_payload(()), icd_dirs=())
    assert result.available is False
    assert any("no resolvió un ejecutable" in issue for issue in result.issues)


def test_discover_missing_probe_payload(monkeypatch):
    monkeypatch.setattr(gguf_profile, "discover_system_icds", lambda dirs=(): ())
    result = discover(None, None, icd_dirs=())
    assert result.available is False
    assert any("No se pudo consultar el runtime" in issue for issue in result.issues)


def test_discover_full_facts_from_runtime_pci(tmp_path, monkeypatch):
    runtime_dir = _make_runtime(tmp_path)
    icd = _make_icd(tmp_path)
    monkeypatch.setattr(gguf_profile, "discover_system_icds", lambda dirs=(): (icd,))
    server = runtime_dir / "llama-server"
    payload = _runtime_payload(server, devices=[_device()])
    result = discover(payload, _detect_payload(), icd_dirs=(str(tmp_path / "icd"),))
    assert result.available is True
    assert result.issues == ()
    assert result.runtime_dir == str(runtime_dir)
    assert result.server_path == str(server)
    assert result.plugin_path == str(runtime_dir / "libggml-vulkan.so")
    assert len(result.devices) == 1
    fact = result.devices[0]
    assert fact.identifier == "Vulkan0"
    assert fact.pci_bdf == "0000:03:00.0"
    assert fact.pci_source == "runtime"
    assert result.icd_candidates == (icd,)


def test_discover_ignores_non_vulkan_and_invalid_identifiers(tmp_path, monkeypatch):
    runtime_dir = _make_runtime(tmp_path)
    monkeypatch.setattr(gguf_profile, "discover_system_icds", lambda dirs=(): ())
    payload = _runtime_payload(
        runtime_dir / "llama-server",
        devices=[
            _device(identifier="Vulkan0", backend="CUDA"),
            _device(identifier="GPU0"),
            _device(identifier="VulkanX"),
        ],
    )
    result = discover(payload, _detect_payload(()), icd_dirs=())
    assert result.devices == ()
    assert any("No se enumeraron dispositivos Vulkan" in issue for issue in result.issues)


def test_discover_pci_fallback_single_gpu_system(tmp_path, monkeypatch):
    runtime_dir = _make_runtime(tmp_path)
    monkeypatch.setattr(gguf_profile, "discover_system_icds", lambda dirs=(): ())
    payload = _runtime_payload(runtime_dir / "llama-server", devices=[_device(pci_bdf=None)])
    result = discover(payload, _detect_payload(("0000:03:00.0",)), icd_dirs=())
    fact = result.devices[0]
    assert fact.pci_bdf == "0000:03:00.0"
    assert fact.pci_source == "system"
    assert fact.pci_verified is False


def test_discover_ambiguous_pci_is_reported_not_guessed(tmp_path, monkeypatch):
    runtime_dir = _make_runtime(tmp_path)
    monkeypatch.setattr(gguf_profile, "discover_system_icds", lambda dirs=(): ())
    payload = _runtime_payload(
        runtime_dir / "llama-server",
        devices=[_device("Vulkan0", pci_bdf=None), _device("Vulkan1", pci_bdf=None)],
    )
    result = discover(payload, _detect_payload(("0000:03:00.0", "0000:04:00.0")), icd_dirs=())
    assert all(fact.pci_bdf is None for fact in result.devices)
    assert any("identidad PCI" in issue and "inequívoca" in issue for issue in result.issues)


def test_discover_no_devices_specific_issue(tmp_path, monkeypatch):
    runtime_dir = _make_runtime(tmp_path)
    monkeypatch.setattr(gguf_profile, "discover_system_icds", lambda dirs=(): ())
    payload = _runtime_payload(runtime_dir / "llama-server", devices=[],
                               enumeration_status="no_devices")
    result = discover(payload, _detect_payload(()), icd_dirs=())
    assert any("no enumeró dispositivos Vulkan" in issue for issue in result.issues)


def test_discover_missing_server_or_plugin_files(tmp_path, monkeypatch):
    runtime_dir = tmp_path / "llama-b10666"
    runtime_dir.mkdir()
    monkeypatch.setattr(gguf_profile, "discover_system_icds", lambda dirs=(): ())
    payload = _runtime_payload(runtime_dir / "llama", devices=[_device()])
    result = discover(payload, _detect_payload(), icd_dirs=())
    assert result.available is True
    assert result.server_path is None
    assert result.plugin_path is None
    assert any("llama-server" in issue for issue in result.issues)
    assert any("libggml-vulkan.so" in issue for issue in result.issues)


def test_discover_missing_icd_reported(tmp_path, monkeypatch):
    runtime_dir = _make_runtime(tmp_path)
    monkeypatch.setattr(gguf_profile, "discover_system_icds", lambda dirs=(): ())
    payload = _runtime_payload(runtime_dir / "llama-server", devices=[_device()])
    result = discover(payload, _detect_payload(), icd_dirs=())
    assert any("manifiesto ICD" in issue for issue in result.issues)


# -- profile building ----------------------------------------------------------

def test_build_profile_success_computes_hashes(tmp_path, monkeypatch):
    runtime_dir = _make_runtime(tmp_path)
    icd = _make_icd(tmp_path)
    monkeypatch.setattr(gguf_profile, "discover_system_icds", lambda dirs=(): (icd,))
    payload = _runtime_payload(runtime_dir / "llama-server", devices=[_device()])
    discovery = discover(payload, _detect_payload(), icd_dirs=(str(tmp_path / "icd"),))
    profile, issues = build_profile(
        discovery, device="Vulkan0", icd_path=icd,
        hash_file=lambda path: "a" * 64 if path.endswith("llama-server") else "b" * 64,
    )
    assert issues == ()
    assert profile.server_sha256 == "a" * 64
    assert profile.plugin_sha256 == "b" * 64
    assert profile.enabled is False
    assert profile.runtime_dir == str(runtime_dir)


def test_build_profile_requires_explicit_device_and_icd(tmp_path, monkeypatch):
    runtime_dir = _make_runtime(tmp_path)
    icd = _make_icd(tmp_path)
    monkeypatch.setattr(gguf_profile, "discover_system_icds", lambda dirs=(): (icd,))
    payload = _runtime_payload(runtime_dir / "llama-server", devices=[_device()])
    discovery = discover(payload, _detect_payload(), icd_dirs=(str(tmp_path / "icd"),))
    profile, issues = build_profile(discovery, device=None, icd_path=None)
    assert profile is None
    assert any("dispositivo" in issue for issue in issues)
    assert any("ICD" in issue for issue in issues)
    profile, issues = build_profile(discovery, device="Vulkan9", icd_path=icd)
    assert profile is None
    profile, issues = build_profile(discovery, device="Vulkan0", icd_path="/otro.json")
    assert profile is None


def test_build_profile_rejects_unresolved_pci(tmp_path, monkeypatch):
    runtime_dir = _make_runtime(tmp_path)
    icd = _make_icd(tmp_path)
    monkeypatch.setattr(gguf_profile, "discover_system_icds", lambda dirs=(): (icd,))
    payload = _runtime_payload(
        runtime_dir / "llama-server",
        devices=[_device("Vulkan0", pci_bdf=None), _device("Vulkan1", pci_bdf=None)],
    )
    discovery = discover(payload, _detect_payload(("0000:03:00.0", "0000:04:00.0")),
                         icd_dirs=(str(tmp_path / "icd"),))
    profile, issues = build_profile(discovery, device="Vulkan0", icd_path=icd)
    assert profile is None
    assert any("identidad PCI" in issue for issue in issues)


def test_build_profile_requires_prepared_discovery(tmp_path):
    discovery = gguf_profile.GgufDiscovery(
        available=False, version=None, runtime_dir=None,
        server_path=None, plugin_path=None, devices=(), icd_candidates=(),
        issues=("runtime ausente",),
    )
    profile, issues = build_profile(discovery, device="Vulkan0", icd_path="/x.json")
    assert profile is None
    assert "runtime ausente" in issues


# -- validation -----------------------------------------------------------------

def test_validate_profile_accepts_unchanged_runtime(tmp_path):
    runtime_dir = _make_runtime(tmp_path)
    icd = _make_icd(tmp_path)
    profile = GgufVulkanProfile(
        server_executable=str(runtime_dir / "llama-server"),
        server_sha256=sha256_file(str(runtime_dir / "llama-server")),
        plugin_sha256=sha256_file(str(runtime_dir / "libggml-vulkan.so")),
        device="Vulkan0",
        pci_bdf="0000:03:00.0",
        icd_path=icd,
        runtime_dir=str(runtime_dir),
    )
    assert validate_profile(profile) == ()


def test_validate_profile_detects_executable_change(tmp_path):
    runtime_dir = _make_runtime(tmp_path)
    icd = _make_icd(tmp_path)
    profile = GgufVulkanProfile(
        server_executable=str(runtime_dir / "llama-server"),
        server_sha256=sha256_file(str(runtime_dir / "llama-server")),
        plugin_sha256=sha256_file(str(runtime_dir / "libggml-vulkan.so")),
        device="Vulkan0",
        pci_bdf="0000:03:00.0",
        icd_path=icd,
        runtime_dir=str(runtime_dir),
    )
    (runtime_dir / "llama-server").write_bytes(b"otro contenido")
    issues = validate_profile(profile)
    assert any("ejecutable llama-server cambió" in issue for issue in issues)
    assert any("No se acepta la nueva identidad automáticamente" in issue for issue in issues)


def test_validate_profile_detects_plugin_change(tmp_path):
    runtime_dir = _make_runtime(tmp_path)
    icd = _make_icd(tmp_path)
    profile = GgufVulkanProfile(
        server_executable=str(runtime_dir / "llama-server"),
        server_sha256=sha256_file(str(runtime_dir / "llama-server")),
        plugin_sha256=sha256_file(str(runtime_dir / "libggml-vulkan.so")),
        device="Vulkan0",
        pci_bdf="0000:03:00.0",
        icd_path=icd,
        runtime_dir=str(runtime_dir),
    )
    (runtime_dir / "libggml-vulkan.so").write_bytes(b"otro plugin")
    issues = validate_profile(profile)
    assert any("libggml-vulkan.so cambió" in issue for issue in issues)


def test_validate_profile_detects_removed_icd(tmp_path):
    runtime_dir = _make_runtime(tmp_path)
    icd = _make_icd(tmp_path)
    profile = GgufVulkanProfile(
        server_executable=str(runtime_dir / "llama-server"),
        server_sha256=sha256_file(str(runtime_dir / "llama-server")),
        plugin_sha256=sha256_file(str(runtime_dir / "libggml-vulkan.so")),
        device="Vulkan0",
        pci_bdf="0000:03:00.0",
        icd_path=icd,
        runtime_dir=str(runtime_dir),
    )
    os.unlink(icd)
    issues = validate_profile(profile)
    assert any("manifiesto ICD" in issue for issue in issues)


def test_validate_profile_detects_provenance_break(tmp_path):
    runtime_dir = _make_runtime(tmp_path)
    icd = _make_icd(tmp_path)
    profile = GgufVulkanProfile(
        server_executable=str(runtime_dir / "llama-server"),
        server_sha256=sha256_file(str(runtime_dir / "llama-server")),
        plugin_sha256=sha256_file(str(runtime_dir / "libggml-vulkan.so")),
        device="Vulkan0",
        pci_bdf="0000:03:00.0",
        icd_path=icd,
        runtime_dir=str(runtime_dir),
    )
    moved = GgufVulkanProfile(
        server_executable=profile.server_executable,
        server_sha256=profile.server_sha256,
        plugin_sha256=profile.plugin_sha256,
        device=profile.device,
        pci_bdf=profile.pci_bdf,
        icd_path=profile.icd_path,
        runtime_dir=str(tmp_path / "otro-runtime"),
    )
    issues = validate_profile(moved)
    assert any("pertenece al runtime" in issue for issue in issues)


def test_validate_profile_detects_missing_executable(tmp_path):
    runtime_dir = _make_runtime(tmp_path)
    icd = _make_icd(tmp_path)
    profile = GgufVulkanProfile(
        server_executable=str(runtime_dir / "llama-server"),
        server_sha256="a" * 64,
        plugin_sha256="b" * 64,
        device="Vulkan0",
        pci_bdf="0000:03:00.0",
        icd_path=icd,
        runtime_dir=str(runtime_dir),
    )
    os.unlink(str(runtime_dir / "llama-server"))
    issues = validate_profile(profile)
    assert any("ya no existe o no es ejecutable" in issue for issue in issues)


# -- observed server projection ---------------------------------------------------

def test_build_observed_server_is_general_non_sse(tmp_path):
    runtime_dir = _make_runtime(tmp_path)
    profile = GgufVulkanProfile(
        server_executable=str(runtime_dir / "llama-server"),
        server_sha256="a" * 64,
        plugin_sha256="b" * 64,
        device="Vulkan0",
        pci_bdf="0000:03:00.0",
        icd_path="/usr/share/vulkan/icd.d/radeon.json",
        runtime_dir=str(runtime_dir),
        enabled=True,
    )
    server = build_observed_server(profile)
    assert server.executable == profile.server_executable
    assert server.sha256 == "a" * 64
    assert server.content_id is None
    assert server.vulkan == ("Vulkan0", "0000:03:00.0", profile.icd_path, "b" * 64)
    assert server.streaming is False
    assert server.general_gguf is True


def test_resolve_saved_profile_states(tmp_path):
    runtime_dir = _make_runtime(tmp_path)
    icd = _make_icd(tmp_path)
    base = GgufVulkanProfile(
        server_executable=str(runtime_dir / "llama-server"),
        server_sha256=sha256_file(str(runtime_dir / "llama-server")),
        plugin_sha256=sha256_file(str(runtime_dir / "libggml-vulkan.so")),
        device="Vulkan0",
        pci_bdf="0000:03:00.0",
        icd_path=icd,
        runtime_dir=str(runtime_dir),
    )
    assert resolve_saved_profile(None) == (None, ())
    assert resolve_saved_profile(base) == (None, ())
    server, issues = resolve_saved_profile(base.with_enabled(True))
    assert issues == ()
    assert server is not None and server.general_gguf is True
    (runtime_dir / "llama-server").write_bytes(b"alterado")
    rejected, issues = resolve_saved_profile(base.with_enabled(True))
    assert rejected is None
    assert any("cambió" in issue for issue in issues)


# -- composition root: startup resolution of the public profile ---------------

def _saved_profile(tmp_path):
    runtime_dir = _make_runtime(tmp_path)
    icd = _make_icd(tmp_path)
    return GgufVulkanProfile(
        server_executable=str(runtime_dir / "llama-server"),
        server_sha256=sha256_file(str(runtime_dir / "llama-server")),
        plugin_sha256=sha256_file(str(runtime_dir / "libggml-vulkan.so")),
        device="Vulkan0",
        pci_bdf="0000:03:00.0",
        icd_path=icd,
        runtime_dir=str(runtime_dir),
    )


def test_app_resolution_without_profile(monkeypatch, tmp_path):
    from castlearq_desktop import app as app_module
    config = tmp_path / "xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    runtime, store, issues = app_module._resolve_public_gguf_runtime(None)
    assert runtime is None
    assert store is not None
    assert store.directory == str(config / "castlearq-desktop")
    assert issues == []
    assert store.load() is None


def test_app_resolution_keeps_private_runtime_untouched(monkeypatch, tmp_path):
    from castlearq_desktop import app as app_module
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    sentinel = build_observed_server(_saved_profile(tmp_path))
    runtime, store, issues = app_module._resolve_public_gguf_runtime(sentinel)
    assert runtime is sentinel
    assert store is None
    assert issues == []


def test_app_resolution_activates_valid_profile(monkeypatch, tmp_path):
    from castlearq_desktop import app as app_module
    profile = _saved_profile(tmp_path).with_enabled(True)
    config = tmp_path / "xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    store = GgufProfileStore(str(config / "castlearq-desktop"))
    store.save(profile)
    runtime, resolved, issues = app_module._resolve_public_gguf_runtime(None)
    assert issues == []
    assert runtime is not None
    assert runtime.general_gguf is True
    assert runtime.streaming is False
    assert runtime.content_id is None
    assert resolved.directory == str(config / "castlearq-desktop")


def test_app_resolution_rejects_invalid_profile(monkeypatch, tmp_path):
    from castlearq_desktop import app as app_module
    profile = _saved_profile(tmp_path).with_enabled(True)
    config = tmp_path / "xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    store = GgufProfileStore(str(config / "castlearq-desktop"))
    store.save(profile)
    with open(profile.server_executable, "wb") as handle:
        handle.write(b"alterado")
    runtime, _, issues = app_module._resolve_public_gguf_runtime(None)
    assert runtime is None
    assert any("cambió" in issue for issue in issues)


def test_app_resolution_reports_unreadable_profile(monkeypatch, tmp_path):
    from castlearq_desktop import app as app_module
    config = tmp_path / "xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    store = GgufProfileStore(str(config / "castlearq-desktop"))
    os.makedirs(store.directory, exist_ok=True)
    with open(store.path, "w", encoding="utf-8") as handle:
        handle.write("{no-es-json")
    runtime, _, issues = app_module._resolve_public_gguf_runtime(None)
    assert runtime is None
    assert issues == []
    with pytest.raises(GgufProfileStoreError):
        store.load()
