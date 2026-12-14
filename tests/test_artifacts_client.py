# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Tests for the ``GET /v1/artifacts`` contract client."""

from __future__ import annotations

import json

import pytest

from castlearq_desktop.core.artifacts_client import (
    ARTIFACTS_URL,
    ArtifactEntry,
    ArtifactsError,
    ArtifactsResult,
    fetch_artifacts,
    parse_artifacts_response,
)


def _artifact(payload: dict) -> ArtifactEntry:
    return ArtifactEntry(**payload)


def test_parse_artifacts_response_keeps_full_identity():
    body = [
        {
            "model_id": "llama-3.1",
            "artifact_id": "artifact-1",
            "content_id": "content-1",
            "filename": "llama-3.1-Q4_K_M.gguf",
            "format": "GGUF",
            "backend": "gguf",
            "quantization": "Q4_K_M",
            "size_bytes": 1234,
            "state": "verified",
            "message": None,
        },
        {
            "model_id": "llama-3.1",
            "artifact_id": "artifact-2",
            "content_id": "content-2",
            "filename": "llama-3.1-openvino.xml",
            "format": "OpenVINO IR",
            "backend": "openvino",
            "quantization": "OpenVINO IR",
            "size_bytes": 2000,
            "state": "downloaded",
            "message": None,
        },
    ]
    entries = parse_artifacts_response(body)
    assert len(entries) == 2
    assert entries[0].model_id == "llama-3.1"
    assert entries[0].artifact_id == "artifact-1"
    assert entries[0].content_id == "content-1"
    assert entries[0].format == "GGUF"
    assert entries[0].backend == "gguf"
    assert len([e for e in entries if e.model_id == "llama-3.1"]) == 2


def test_parse_artifacts_response_skips_unidentifiable_entries():
    body = [
        {"filename": "no-model-id.xml", "format": "OpenVINO IR"},
        {"model_id": "no-filename.gguf", "format": "GGUF"},
        {"filename": "ok.gguf", "model_id": "ok", "format": "GGUF"},
    ]
    entries = parse_artifacts_response(body)
    assert [e.model_id for e in entries] == ["ok"]


def test_parse_artifacts_response_accepts_known_extra_fields():
    body = [
        {
            "model_id": "x",
            "filename": "x.xml",
            "format": "OpenVINO IR",
            "backend": "openvino",
            "quantization": "OpenVINO IR",
            "size_bytes": 1,
            "state": "verified",
            "artifact_id": "a-1",
            "content_id": "c-1",
            "message": None,
        }
    ]
    entries = parse_artifacts_response(body)
    entry = entries[0]
    assert entry.artifact_id == "a-1"
    assert entry.content_id == "c-1"
    assert entry.size_bytes == 1
    assert entry.state == "verified"


def test_parse_artifacts_response_rejects_non_list():
    for bad in (None, "not a list", 1, {"models": []}):
        with pytest.raises(ArtifactsError):
            parse_artifacts_response(bad)


def _payload(entries, **extra) -> bytes:
    return json.dumps(entries).encode("utf-8")


def test_fetch_artifacts_valid_payload(monkeypatch):
    captured: dict[str, object] = {}

    def fake_fetch(deadline=None):
        captured["deadline"] = deadline
        return _payload([
            {
                "model_id": "llama-3.1",
                "artifact_id": "artifact-1",
                "content_id": "content-1",
                "filename": "llama-3.1-Q4_K_M.gguf",
                "format": "GGUF",
                "backend": "gguf",
                "quantization": "Q4_K_M",
                "size_bytes": 1234,
                "state": "verified",
            }
        ])

    monkeypatch.setattr("castlearq_desktop.core.artifacts_client._urllib_fetch", fake_fetch)
    result = fetch_artifacts()
    assert result.error is None
    assert len(result.artifacts) == 1
    assert result.artifacts[0].artifact_id == "artifact-1"
    assert captured["deadline"] is None


def test_fetch_artifacts_http_error(monkeypatch):
    def fake_fetch(deadline=None):
        raise Exception("boom")

    monkeypatch.setattr("castlearq_desktop.core.artifacts_client._urllib_fetch", fake_fetch)
    result = fetch_artifacts()
    assert result.error is not None


def test_fetch_artifacts_url_error(monkeypatch):
    from urllib.error import URLError

    def fake_fetch(deadline=None):
        raise URLError("no route")

    monkeypatch.setattr("castlearq_desktop.core.artifacts_client._urllib_fetch", fake_fetch)
    result = fetch_artifacts()
    assert result.error is not None


def test_fetch_artifacts_invalid_json(monkeypatch):
    def fake_fetch(deadline=None):
        return b"{not json"

    monkeypatch.setattr("castlearq_desktop.core.artifacts_client._urllib_fetch", fake_fetch)
    result = fetch_artifacts()
    assert result.error is not None


def test_fetch_artifacts_invalid_response_shape(monkeypatch):
    result = fetch_artifacts(fetch=lambda **_: b'{"artifacts":{}}')
    assert result.artifacts is None
    assert result.error == "La respuesta de artefactos no tiene un formato válido"


@pytest.mark.parametrize("body", [b'{"artifacts":[]}', b"[]"])
def test_fetch_artifacts_empty_inventory_is_success(body):
    result = fetch_artifacts(fetch=lambda **_: body)
    assert result.artifacts == ()
    assert result.error is None


def test_parse_vulkan_chat_offer_with_strict_device_id():
    common = {"model_id": "demo", "filename": "demo.gguf"}
    good, bad = parse_artifacts_response([
        {**common, "chat_vulkan": {"identifier": "Vulkan0", "name": "GPU registrada"}},
        {**common, "chat_vulkan": {"identifier": "GPU", "name": "Sin identificar"}},
    ])
    assert good.chat_vulkan.identifier == "Vulkan0"
    assert good.chat_vulkan.name == "GPU registrada"
    assert bad.chat_vulkan is None


def test_context_capabilities_keep_pending_profiles_separate_from_choices():
    (advertised, old, malformed) = parse_artifacts_response([
        {
            "model_id": "demo", "filename": "demo.gguf",
            "chat_context": {"default_tokens": 1024,
                             "profiles": {"CPU": [1024], "Vulkan0": [1024, 2048]},
                             "pending": {"CPU": [2048, 4096], "Vulkan0": [4096]}},
        },
        {"model_id": "old", "filename": "old.gguf"},
        {"model_id": "bad", "filename": "bad.gguf",
         "chat_context": {"default_tokens": 1024, "profiles": {"CPU": [True, "4096"]}}},
    ])
    assert advertised.chat_context.profiles == {"CPU": (1024,), "Vulkan0": (1024, 2048)}
    assert advertised.chat_context.pending == {"CPU": (2048, 4096), "Vulkan0": (4096,)}
    assert old.chat_context is None and malformed.chat_context is None


def test_flexible_context_is_device_specific_and_malformed_ranges_fall_back_to_profiles():
    (entry,) = parse_artifacts_response([{
        "model_id": "demo", "filename": "demo.gguf",
        "chat_context": {
            "default_tokens": 1024,
            "profiles": {"CPU": [1024, 2048], "Vulkan0": [1024]},
            "pending": {"CPU": [4096]},
            "flexible": {
                "CPU": {"min_tokens": 1024, "max_tokens": 8192, "step_tokens": 256,
                        "suggested_tokens": [4096, 8192, 8193, True, "3072", 4096]},
                "Vulkan0": {"min_tokens": 1024, "max_tokens": 8192, "step_tokens": 0},
                "Vulkan1": {"min_tokens": 1024, "max_tokens": 8192, "step_tokens": 256},
            },
        },
    }])
    context = entry.chat_context
    assert context.profiles == {"CPU": (1024, 2048), "Vulkan0": (1024,)}
    assert set(context.flexible) == {"CPU"}
    policy = context.flexible["CPU"]
    assert policy.suggested_tokens == (4096, 8192)
    assert policy.allows(3072)
    assert not policy.allows(3073)
    assert not policy.allows(8448)
