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

"""Tests for Core's chat HTTP client.

The transport is always faked: no socket is opened and no real inference is
attempted. The fixtures replay the response shapes Core's own chat routes
answer with, so the contract is checked against the real one.
"""

from __future__ import annotations

import json
from typing import Any, Optional

import pytest

from castlearq_desktop.core.chat_client import (
    CHAT_SESSIONS_PATH,
    ChatClientError,
    CoreChatClient,
    default_chat_base_url,
    translate_error,
)

SESSION_ID = "0f0d1b2c-3d4e-4f50-8a1b-2c3d4e5f6071"


class RecordingTransport:
    """Fake transport recording every call and replaying fixed answers."""

    def __init__(self, answers: list[tuple[int, Optional[bytes]]]) -> None:
        self._answers = list(answers)
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        method: str,
        path: str,
        body: Optional[bytes] = None,
        timeout: float = 30.0,
    ) -> tuple[int, Optional[bytes]]:
        self.calls.append(
            {
                "method": method,
                "path": path,
                "body": json.loads(body.decode("utf-8")) if body else None,
                "timeout": timeout,
            }
        )
        if not self._answers:
            raise AssertionError("unexpected extra HTTP call")
        return self._answers.pop(0)


def _json(payload: dict) -> bytes:
    return json.dumps(payload).encode("utf-8")


# -- session creation -------------------------------------------------------


def test_create_session_posts_the_logical_selectors() -> None:
    transport = RecordingTransport(
        [
            (
                201,
                _json(
                    {
                        "session_id": SESSION_ID,
                        "model_id": "demo-model",
                        "status": "ready",
                    }
                ),
            )
        ]
    )
    client = CoreChatClient("http://127.0.0.1:8000", transport=transport)

    info = client.create_session(
        "demo-model", filename="demo.gguf", quantization="Q4_K_M"
    )

    assert info.session_id == SESSION_ID
    assert info.model_id == "demo-model"
    assert info.status == "ready"
    call = transport.calls[0]
    assert call["method"] == "POST"
    assert call["path"] == CHAT_SESSIONS_PATH
    assert call["body"] == {
        "model_id": "demo-model",
        "filename": "demo.gguf",
        "quantization": "Q4_K_M",
    }


def test_create_session_omits_absent_selectors() -> None:
    transport = RecordingTransport(
        [(201, _json({"session_id": SESSION_ID, "model_id": "m", "status": "ready"}))]
    )
    client = CoreChatClient("http://127.0.0.1:8000", transport=transport)

    client.create_session("m")

    assert transport.calls[0]["body"] == {"model_id": "m"}


def test_create_openvino_session_posts_the_requested_device() -> None:
    transport = RecordingTransport(
        [
            (
                201,
                _json(
                    {
                        "session_id": SESSION_ID,
                        "model_id": "openvino-model",
                        "status": "ready",
                    }
                ),
            )
        ]
    )
    client = CoreChatClient("http://127.0.0.1:8000", transport=transport)

    client.create_session(
        "openvino-model", filename="model.xml", device="GPU"
    )

    assert transport.calls[0]["body"] == {
        "model_id": "openvino-model",
        "filename": "model.xml",
        "device": "GPU",
    }


def test_create_session_requires_a_model() -> None:
    client = CoreChatClient(
        "http://127.0.0.1:8000", transport=RecordingTransport([])
    )
    with pytest.raises(ChatClientError) as excinfo:
        client.create_session("   ")
    assert excinfo.value.reason == "invalid_request"


def test_create_session_rejects_a_missing_session_id() -> None:
    transport = RecordingTransport([(201, _json({"model_id": "m"}))])
    client = CoreChatClient("http://127.0.0.1:8000", transport=transport)
    with pytest.raises(ChatClientError) as excinfo:
        client.create_session("m")
    assert excinfo.value.reason == "malformed_response"


# -- turns ------------------------------------------------------------------


def test_send_turn_posts_the_prompt_and_reads_the_answer() -> None:
    transport = RecordingTransport(
        [
            (
                200,
                _json(
                    {
                        "session_id": SESSION_ID,
                        "response": "hola",
                        "turn_count": 1,
                    }
                ),
            )
        ]
    )
    client = CoreChatClient("http://127.0.0.1:8000", transport=transport)

    result = client.send_turn(SESSION_ID, "¿qué tal?")

    assert result.response == "hola"
    assert result.turn_count == 1
    call = transport.calls[0]
    assert call["method"] == "POST"
    assert call["path"] == f"{CHAT_SESSIONS_PATH}/{SESSION_ID}/turns"
    assert call["body"] == {"prompt": "¿qué tal?"}


def test_send_turn_rejects_an_empty_prompt() -> None:
    client = CoreChatClient(
        "http://127.0.0.1:8000", transport=RecordingTransport([])
    )
    with pytest.raises(ChatClientError) as excinfo:
        client.send_turn(SESSION_ID, "   ")
    assert excinfo.value.reason == "empty_prompt"


def test_send_turn_requires_a_session() -> None:
    client = CoreChatClient(
        "http://127.0.0.1:8000", transport=RecordingTransport([])
    )
    with pytest.raises(ChatClientError) as excinfo:
        client.send_turn("", "hola")
    assert excinfo.value.reason == "no_session"


def test_an_empty_response_is_not_an_error() -> None:
    transport = RecordingTransport(
        [(200, _json({"session_id": SESSION_ID, "response": "", "turn_count": 2}))]
    )
    client = CoreChatClient("http://127.0.0.1:8000", transport=transport)
    result = client.send_turn(SESSION_ID, "hola")
    assert result.response == ""
    assert result.turn_count == 2


def test_a_malformed_turn_body_is_refused() -> None:
    transport = RecordingTransport([(200, b"not json")])
    client = CoreChatClient("http://127.0.0.1:8000", transport=transport)
    with pytest.raises(ChatClientError) as excinfo:
        client.send_turn(SESSION_ID, "hola")
    assert excinfo.value.reason == "malformed_response"


# -- session deletion -------------------------------------------------------


def test_delete_session_uses_the_delete_verb() -> None:
    transport = RecordingTransport([(204, None)])
    client = CoreChatClient("http://127.0.0.1:8000", transport=transport)

    client.delete_session(SESSION_ID)

    call = transport.calls[0]
    assert call["method"] == "DELETE"
    assert call["path"] == f"{CHAT_SESSIONS_PATH}/{SESSION_ID}"
    assert call["body"] is None


def test_delete_session_is_idempotent_for_an_unknown_session() -> None:
    transport = RecordingTransport([(404, None)])
    client = CoreChatClient("http://127.0.0.1:8000", transport=transport)
    client.delete_session(SESSION_ID)  # must not raise


def test_delete_session_without_an_id_does_nothing() -> None:
    transport = RecordingTransport([])
    client = CoreChatClient("http://127.0.0.1:8000", transport=transport)
    client.delete_session("")
    assert transport.calls == []


# -- error translation ------------------------------------------------------


@pytest.mark.parametrize(
    "status,reason",
    [
        (400, "invalid_request"),
        (403, "not_admitted"),
        (404, "not_found"),
        (409, "busy"),
        (422, "preparation_failed"),
        (500, "core_failure"),
        (503, "runtime_unavailable"),
    ],
)
def test_every_core_status_maps_to_an_actionable_message(
    status: int, reason: str
) -> None:
    error = translate_error(status, b"")
    assert error.status == status
    assert error.reason == reason
    assert error.user_message.strip()


def test_an_unknown_status_still_produces_a_message() -> None:
    error = translate_error(418, b"")
    assert error.reason == "http_error"
    assert error.user_message.strip()


def test_a_failed_turn_raises_the_translated_error() -> None:
    transport = RecordingTransport([(409, b"")])
    client = CoreChatClient("http://127.0.0.1:8000", transport=transport)
    with pytest.raises(ChatClientError) as excinfo:
        client.send_turn(SESSION_ID, "hola")
    assert excinfo.value.status == 409
    assert excinfo.value.reason == "busy"


def test_a_transport_failure_is_reported_without_a_status() -> None:
    def boom(method, path, body=None, timeout=30.0):
        raise OSError("connection reset")

    client = CoreChatClient("http://127.0.0.1:8000", transport=boom)
    with pytest.raises(ChatClientError) as excinfo:
        client.create_session("m")
    assert excinfo.value.status is None
    assert excinfo.value.reason == "transport_error"


def test_the_default_base_url_is_the_loopback_core() -> None:
    assert default_chat_base_url() == "http://127.0.0.1:8000"


def test_observed_session_requires_confirmation_and_keeps_physical_selectors():
    transport = RecordingTransport([(201, _json({
        "session_id": SESSION_ID, "model_id": "demo", "status": "ready", "mode": "observed_gguf",
    }))])
    client = CoreChatClient(transport=transport)
    info = client.create_session("demo", device="CPU", content_id="a"*64, artifact_id="physical",
                                 observed_gguf=True)
    assert info.session_id == SESSION_ID
    assert transport.calls[0]["body"] == {
        "model_id": "demo", "device": "CPU", "content_id": "a"*64,
        "artifact_id": "physical", "mode": "observed_gguf",
    }
    assert transport.calls[0]["timeout"] == 90


def test_legacy_confirmation_is_closed_and_never_used_as_observed():
    transport = RecordingTransport([
        (201, _json({"session_id": SESSION_ID, "model_id": "demo", "status": "ready"})),
        (204, None),
    ])
    client = CoreChatClient(transport=transport)
    with pytest.raises(ChatClientError) as caught:
        client.create_session("demo", device="CPU", content_id="a"*64, observed_gguf=True)
    assert caught.value.reason == "observed_unavailable"
    assert transport.calls[1]["method"] == "DELETE"
    assert transport.calls[1]["path"] == f"{CHAT_SESSIONS_PATH}/{SESSION_ID}"


@pytest.mark.parametrize(("status", "code", "reason"), [
    (422, "CHAT_OBSERVED_UNAVAILABLE", "observed_unavailable"),
    (422, "CHAT_CONTEXT_EXCEEDED", "context_exceeded"),
    (403, "CHAT_OBSERVED_AUTHORIZATION_FAILED", "not_admitted"),
])
def test_observed_errors_are_distinguished(status, code, reason):
    assert translate_error(status, _json({"error_code": code})).reason == reason


def test_cancel_requires_runtime_confirmation_for_the_same_operation(monkeypatch):
    monkeypatch.setattr("castlearq_desktop.core.chat_client.time.sleep", lambda _: None)
    operation = "11111111-1111-4111-8111-111111111111"
    transport = RecordingTransport([
        (202, _json({"operation_id": operation, "status": "pending", "session_status": "canceling"})),
        (200, _json({"operation_id": operation, "status": "cancelled", "session_status": "closed"})),
    ])
    CoreChatClient(transport=transport).cancel_turn(SESSION_ID, operation)
    assert [call["body"] for call in transport.calls] == [{"operation_id": operation}] * 2
    assert all(call["path"] == f"{CHAT_SESSIONS_PATH}/{SESSION_ID}/cancel" for call in transport.calls)


def test_cancel_timeout_is_not_confirmation(monkeypatch):
    timeout = iter((0, 0, 12, 12))
    monkeypatch.setattr("castlearq_desktop.core.chat_client.time.monotonic", lambda: next(timeout))
    monkeypatch.setattr("castlearq_desktop.core.chat_client.time.sleep", lambda _: None)
    transport = RecordingTransport([(202, _json({"operation_id": "id", "status": "pending"}))])
    with pytest.raises(ChatClientError) as caught:
        CoreChatClient(transport=transport).cancel_turn(SESSION_ID, "id")
    assert caught.value.reason == "cancel_unconfirmed"


@pytest.mark.parametrize("confirmed,cancel_supported", [(None, True), ("Vulkan1", True), ("Vulkan0", False)])
def test_vulkan_session_requires_core_to_confirm_device_and_cancel(confirmed, cancel_supported):
    transport = RecordingTransport([(201, _json({
        "session_id": SESSION_ID, "mode": "observed_gguf", "device": confirmed,
        "cancel_supported": cancel_supported,
    })), (204, None)])
    client = CoreChatClient(transport=transport)
    with pytest.raises(ChatClientError, match="dispositivo Vulkan"):
        client.create_session("demo", device="Vulkan0", content_id="a"*64, observed_gguf=True)
    assert transport.calls[0]["body"]["device"] == "Vulkan0"
    assert transport.calls[1]["method"] == "DELETE"


@pytest.mark.parametrize("value", [False, True, 0, 513, 2048, "32", 32.0, None])
def test_observed_turn_rejects_invalid_max_tokens_before_transport(value):
    transport = RecordingTransport([])
    client = CoreChatClient(transport=transport)
    with pytest.raises(ChatClientError) as error:
        client.send_turn(SESSION_ID, "Hola", operation_id="operation", max_tokens=value)
    assert error.value.reason == "invalid_token_limit"
    assert not transport.calls


@pytest.mark.parametrize("advertisement", [
    None,
    {"scope": "unknown", "min_tokens": 1, "default_max_tokens": 32, "max_tokens": 1022},
    {"scope": "session_context_ceiling", "min_tokens": 1, "default_max_tokens": 32, "max_tokens": 2048, "context_tokens": 1024},
    {"scope": "session_context_ceiling", "min_tokens": True, "default_max_tokens": 32, "max_tokens": 1022, "context_tokens": 1024},
    {"scope": "legacy_contract", "min_tokens": 1, "default_max_tokens": 32, "max_tokens": 1022},
])
def test_absent_or_invalid_generation_limits_keep_safe_fallback(advertisement):
    client = CoreChatClient(transport=RecordingTransport([(201, _json({
        "session_id": SESSION_ID, "mode": "observed_gguf", "cancel_supported": True,
        "generation_limits": advertisement,
    }))]))
    info = client.create_session("demo", device="CPU", content_id="a"*64, observed_gguf=True)
    assert info.generation_limits is None


@pytest.mark.parametrize("confirmation,effective", [(2048, 2048), (None, 2048), (2048, 1024), (4096, 2048)])
def test_explicit_context_must_be_confirmed_or_session_is_released(confirmation, effective):
    transport = RecordingTransport([(201, _json({
        "session_id": SESSION_ID, "mode": "observed_gguf", "model_id": "demo", "cancel_supported": True,
        "context_size": confirmation,
        "generation_limits": {
            "min_tokens": 1, "default_max_tokens": 32, "max_tokens": 1022,
            "scope": "session_context_ceiling", "context_tokens": effective,
        },
    })), (204, None)])
    client = CoreChatClient(transport=transport)
    if confirmation == effective == 2048:
        info = client.create_session("demo", device="CPU", content_id="a"*64, observed_gguf=True, context_size=2048)
        assert info.generation_limits.context_tokens == 2048
        assert len(transport.calls) == 1
    else:
        with pytest.raises(ChatClientError) as error:
            client.create_session("demo", device="CPU", content_id="a"*64, observed_gguf=True, context_size=2048)
        assert error.value.reason == "context_unverified"
        assert transport.calls[-1]["method"] == "DELETE"
    assert transport.calls[0]["body"]["context_size"] == 2048


@pytest.mark.parametrize(("status", "body", "expected"), [
    (422, {"error_code": "CHAT_CONTEXT_MISMATCH", "requested_context_size": 12288, "effective_context_size": 8192},
     "Se solicitaron 12288 tokens y el runtime informó 8192"),
    (503, {"error_code": "CHAT_CONTEXT_RESOURCES_UNAVAILABLE"}, "Elige una menor"),
])
def test_flexible_open_failure_is_readable(status, body, expected):
    client = CoreChatClient(transport=lambda *_: (status, json.dumps(body).encode()))
    with pytest.raises(ChatClientError, match=expected):
        client.create_session("demo", observed_gguf=True, content_id="a" * 64, device="CPU", context_size=12288)



def test_invalid_openvino_metrics_remain_unavailable():
    from castlearq_desktop.core.execution_info import GenerationMetrics

    raw = {
        "source": "openvino_genai", "scope": "turn", "requested_device": "CPU",
        "input_tokens": True, "generated_tokens": 0, "ttft_seconds": 1e308,
        "generation_time_seconds": float("inf"), "inference_time_seconds": -1,
        "request_time_seconds": .4, "generation_tokens_per_second": float("nan"),
    }
    metrics = GenerationMetrics.from_payload(raw)
    assert metrics.generated_tokens == 0 and metrics.request_time_seconds == .4
    assert metrics.input_tokens is metrics.ttft_seconds is metrics.generation_time_seconds is None
    assert metrics.inference_time_seconds is metrics.generation_tokens_per_second is None
    assert GenerationMetrics.from_payload({**raw, "requested_device": "GPU"}) is None


@pytest.mark.parametrize(("http_status", "code", "phase", "expected_reason", "expected_phase"), [
    (403, "RUNTIME_NOT_FOUND", "Preparación de sesión", "runtime_unavailable", "Configuración"),
    (403, "ADMISSION_NOT_EVALUATED", "Preparación de sesión", "evaluation_pending", "Evaluación"),
    (403, "ADMISSION_INSUFFICIENT_EVIDENCE", "Preparación de sesión", "not_admitted", "Admisión"),
    (400, "REQUEST_INVALID", "Preparación de sesión", "invalid_request", "Preparación de sesión"),
    (422, "EXECUTION_PREPARATION_FAILED", "Preparación de sesión", "preparation_failed", "Preparación"),
    (503, "EXECUTION_FAILED", "Generación", "generation_failed", "Generación"),
])
def test_chat_diagnostic_displays_safe_code_phase_and_action(
    http_status, code, phase, expected_reason, expected_phase
):
    error = translate_error(http_status, _json({"error_code": code, "error": "Authorization: Bearer private-token"}),
                            phase=phase)
    assert (error.reason, error.core_code, error.phase) == (expected_reason, code, expected_phase)
    assert code in str(error) and expected_phase in str(error) and error.action in str(error)
    assert "private-token" not in str(error)


def test_chat_preparation_can_explain_policy_denial_but_keeps_wire_code():
    error = translate_error(422, _json({
        "error_code": "EXECUTION_PREPARATION_FAILED",
        "error": "Execution denied by evaluation admission; deny-by-default applies (verdict='insufficient_evidence')",
    }))
    assert error.reason == "not_admitted"
    assert error.core_code == "EXECUTION_PREPARATION_FAILED"
    assert error.phase == "Admisión"


def test_chat_does_not_render_unrecognized_protocol_data():
    error = translate_error(451, _json({"error_code": "SECRET_DEVICE_TOKEN", "error": "https://token@server/path"}))
    assert error.core_code is None and "token" not in str(error).lower()
