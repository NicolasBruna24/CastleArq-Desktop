# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Tests for the ``POST /v1/run`` contract client."""

from __future__ import annotations

import json
from urllib.error import URLError

import pytest

from castlearq_desktop.core.run_client import (
    CoreRunClient,
    RunClientError,
    RunResult,
    translate_error,
)


def _resp(status, body=None):
    if body is not None and not isinstance(body, bytes):
        body = body.encode("utf-8")
    return lambda *_: (status, body)


def _ok(payload=None):
    payload = payload or {"model_id": "m", "output": "hello"}
    return 200, json.dumps(payload).encode("utf-8")


def test_run_request_carries_executable_identity():
    calls: dict[str, object] = {}

    def transport(method, path, body, timeout=30.0):
        captured = json.loads(body.decode("utf-8"))
        calls["body"] = captured
        return _ok({"model_id": "llama-3.1", "output": "hello"})

    client = CoreRunClient("http://test", transport=transport)
    r = client.run(
        "llama-3.1",
        "hi",
        artifact_id="artifact-1",
        content_id="content-1",
        quantization="Q4_K_M",
        max_tokens=16,
    )
    assert r.model_id == "llama-3.1"
    assert r.output == "hello"
    assert calls["body"] == {
        "model_id": "llama-3.1",
        "prompt": "hi",
        "artifact_id": "artifact-1",
        "content_id": "content-1",
        "quantization": "Q4_K_M",
        "max_tokens": 16,
    }


def test_run_request_without_executable_identity():
    calls: dict[str, object] = {}

    def transport(method, path, body, timeout=30.0):
        calls["body"] = json.loads(body.decode("utf-8"))
        return _ok({"model_id": "llama-3.1", "output": "hello"})

    client = CoreRunClient("http://test", transport=transport)
    r = client.run("llama-3.1", "hi")
    assert r.model_id == "llama-3.1"
    assert calls["body"] == {"model_id": "llama-3.1", "prompt": "hi"}


def test_run_request_validation():
    client = CoreRunClient("http://x")
    for bad in (dict(model_id="", prompt="hi"), dict(model_id="m", prompt=""), dict(model_id=1, prompt="hi")):
        try:
            client.run(**bad)
        except RunClientError:
            continue
        raise AssertionError(f"expected validation error for {bad}")
    try:
        client.run("m", "hi", artifact_id="  ")
    except RunClientError:
        pass
    else:
        raise AssertionError("expected validation error for whitespace artifact_id")


def test_run_request_transmits_optional_fields():
    calls: dict[str, object] = {}

    def transport(method, path, body, timeout=30.0):
        calls["body"] = json.loads(body.decode("utf-8"))
        calls["transport_timeout"] = timeout
        return _ok()

    client = CoreRunClient("http://test", transport=transport)
    client.run(
        "m",
        "p",
        filename="x.gguf",
        backend="CPU",
        timeout=10.0,
        max_tokens=128,
    )
    assert calls["body"] == {
        "model_id": "m",
        "prompt": "p",
        "filename": "x.gguf",
        "backend": "CPU",
        "timeout": 10.0,
        "max_tokens": 128,
    }
    assert calls["transport_timeout"] == 100.0


def test_run_http_errors_map_to_client_errors():
    body = json.dumps({"error": "boom"}).encode()
    for status, expected_reason in [
        (400, "bad_request"),
        (403, "not_admitted"),
        (404, "not_found"),
        (409, "busy"),
        (422, "preparation_failed"),
        (503, "runtime_unavailable"),
        (500, "core_failure"),
    ]:
        client = CoreRunClient("http://x", transport=_resp(status, json.dumps({"error": "boom"})))
        try:
            client.run("m", "p")
        except RunClientError as exc:
            assert exc.reason == expected_reason
        else:
            raise AssertionError(f"expected RunClientError for status {status}")


def test_run_invalid_response():
    client = CoreRunClient("http://x", transport=_resp(200, b"{bad"))
    try:
        client.run("m", "p")
    except RunClientError as exc:
        assert exc.reason == "invalid_response"
    else:
        raise AssertionError("expected invalid response error")


def test_translate_error_400_with_detail():
    from castlearq_desktop.core.run_client import translate_error

    status, body = 400, json.dumps({"error": "artifact id required"}).encode()
    exc = translate_error(status, body)
    assert exc.reason == "bad_request"
    assert "artifact id required" in exc.user_message


@pytest.mark.parametrize("error, reason", [
    (URLError(ConnectionRefusedError()), "unreachable"),
    (URLError(TimeoutError()), "timeout"),
    (TimeoutError(), "timeout"),
])
def test_urllib_classifies_transport_errors(monkeypatch, error, reason):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr("castlearq_desktop.core.run_client._urllib_request.urlopen", fail)
    with pytest.raises(RunClientError) as caught:
        CoreRunClient().run("m", "p")
    assert caught.value.reason == reason


def test_admission_preserves_public_code_and_verdict():
    body = json.dumps({
        "error": "execution refused",
        "error_code": "ADMISSION_INSUFFICIENT_EVIDENCE",
        "admission": {"status": "evaluated", "verdict": "insufficient_evidence"},
    })
    with pytest.raises(RunClientError) as caught:
        CoreRunClient(transport=_resp(403, body)).run("m", "p")
    assert caught.value.status == 403
    assert caught.value.error_code == "ADMISSION_INSUFFICIENT_EVIDENCE"
    assert caught.value.admission == {"status": "evaluated", "verdict": "insufficient_evidence"}


def test_run_rejects_empty_output():
    with pytest.raises(RunClientError, match="respuesta vacía"):
        CoreRunClient(transport=_resp(200, '{"model_id":"m","output":" "}')).run("m", "p")
