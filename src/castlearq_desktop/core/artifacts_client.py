# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""HTTP client for GET /v1/artifacts with injectable transport.

Core is the authority over artifact identity. ``GET /v1/artifacts`` exposes the
locally stored artifacts with their full identity (``model_id``,
``artifact_id``, ``content_id``, ``format``, ``backend``, ``filename``,
``quantization`` and ``state``). Desktop consumes this contract to represent
every artifact and to let the user select one explicitly before execution.

No network is performed by default: *fetch* is injectable and the default
transport uses stdlib ``urllib`` against the loopback Core URL (``httpx`` is
not a declared dependency and new dependencies are not authorized).
"""

from __future__ import annotations

from castlearq_desktop.core import deb_transport


from dataclasses import dataclass, field
import re
from typing import Any, Callable, Optional, Mapping

from urllib import request as _urllib_request
from urllib.error import HTTPError as _UrllibHTTPError
from urllib.error import URLError as _UrllibURLError

ARTIFACTS_URL = "http://127.0.0.1:8000/v1/artifacts"
MAX_REQUEST_TIMEOUT_SECONDS = 4.0


class ArtifactsError(Exception):
    """Failure while fetching or validating the artifact catalog from Core."""

    def __init__(self, user_message: str, *, technical_context: Optional[Mapping[str, Any]] = None) -> None:
        self.user_message = user_message
        self.technical_context: Mapping[str, Any] = dict(technical_context or {})
        super().__init__(self.user_message)


@dataclass(frozen=True)
class VulkanChatDevice:
    identifier: str
    name: str
    device_fingerprint: str | None = None


def _chat_vulkan(raw: object) -> VulkanChatDevice | None:
    if not isinstance(raw, dict):
        return None
    identifier, name = raw.get("identifier"), raw.get("name")
    if not isinstance(identifier, str) or not re.fullmatch(r"Vulkan[0-9]+", identifier):
        return None
    fingerprint = raw.get("device_fingerprint")
    if not isinstance(fingerprint, str) or re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None:
        fingerprint = None
    return VulkanChatDevice(
        identifier, name.strip() if isinstance(name, str) and name.strip() else "Vulkan", fingerprint,
    )


@dataclass(frozen=True)
class GGUFChatOffer:
    device: VulkanChatDevice
    default_context_tokens: int
    default_max_tokens: int | None = None
    max_tokens: int | None = None


def _gguf_chat(raw: object) -> GGUFChatOffer | None:
    if not isinstance(raw, dict) or (
        raw.get("mode"), raw.get("status"), raw.get("backend")
    ) != ("observed_gguf", "evaluation_pending", "Vulkan"):
        return None
    device = _chat_vulkan(raw.get("device"))
    default = raw.get("default_context_tokens")
    if device is None or not device.device_fingerprint or type(default) is not int or not 0 < default <= 2**31 - 1:
        return None
    budget, maximum = raw.get("default_max_tokens"), raw.get("max_tokens")
    if type(budget) is int and type(maximum) is int and 1 <= budget <= maximum < default:
        return GGUFChatOffer(device, default, budget, maximum)
    return GGUFChatOffer(device, default)


@dataclass(frozen=True)
class FlexibleChatContext:
    min_tokens: int
    max_tokens: int
    step_tokens: int
    suggested_tokens: tuple[int, ...]

    def allows(self, size: int) -> bool:
        return self.min_tokens <= size <= self.max_tokens and (size - self.min_tokens) % self.step_tokens == 0


@dataclass(frozen=True)
class ChatContextProfiles:
    default_tokens: int
    profiles: dict[str, tuple[int, ...]]
    pending: dict[str, tuple[int, ...]]
    flexible: dict[str, FlexibleChatContext] = field(default_factory=dict)


def _flexible_context(raw: object, default: int) -> FlexibleChatContext | None:
    if not isinstance(raw, dict):
        return None
    minimum, maximum, step = (raw.get(key) for key in ("min_tokens", "max_tokens", "step_tokens"))
    if not (
        all(type(value) is int for value in (minimum, maximum, step))
        and 1 <= minimum <= default <= maximum <= 2**31 - 1
        and 1 <= step <= 2**31 - 1
    ):
        return None
    policy = FlexibleChatContext(minimum, maximum, step, ())
    if not policy.allows(default) or not policy.allows(maximum):
        return None
    suggested = raw.get("suggested_tokens")
    choices = () if not isinstance(suggested, list) else tuple(sorted({
        size for size in suggested if type(size) is int and policy.allows(size)
    }))
    return FlexibleChatContext(minimum, maximum, step, choices)


def _chat_context(raw: object) -> ChatContextProfiles | None:
    if not isinstance(raw, dict):
        return None

    def parse_sizes(items: object) -> dict[str, tuple[int, ...]]:
        if not isinstance(items, dict):
            return {}
        return {
            device: tuple(sorted(set(sizes))) for device, sizes in items.items()
            if isinstance(device, str) and (device == "CPU" or re.fullmatch(r"Vulkan[0-9]+", device))
            and isinstance(sizes, list) and sizes
            and all(type(size) is int and 0 < size <= 2**31 - 1 for size in sizes)
        }

    default = raw.get("default_tokens")
    if type(default) is not int or not 0 < default <= 2**31 - 1:
        return None
    profiles = {device: sizes for device, sizes in parse_sizes(raw.get("profiles")).items() if default in sizes}
    if not profiles:
        return None
    pending = parse_sizes(raw.get("pending"))
    advertised = raw.get("flexible")
    flexible = {}
    if isinstance(advertised, dict):
        for device in profiles:
            if (policy := _flexible_context(advertised.get(device), default)) is not None:
                flexible[device] = policy
    return ChatContextProfiles(default, profiles, pending, flexible)


@dataclass(frozen=True)
class ArtifactSplit:
    entrypoint: str | None
    package_content_id: str | None
    size_bytes: int | None
    filenames: tuple[str, ...]


def _optional_text(value):
    if isinstance(value, dict):
        value = value.get("value")
    return value if isinstance(value, str) and value else None


def artifact_split(item):
    split = item.get("split")
    if not isinstance(split, dict):
        return None
    files = split.get("files")
    size = split.get("size_bytes")
    return ArtifactSplit(
        _optional_text(split.get("entrypoint")), _optional_text(split.get("package_content_id")),
        size if type(size) is int else None,
        tuple(part["filename"] for part in files if isinstance(part, dict)
              and isinstance(part.get("filename"), str)) if isinstance(files, list) else (),
    )


def artifact_execution(item):
    if item.get("execution_available") is False or item.get("split") is not None:
        return False
    return True if item.get("execution_available") is True else None


@dataclass(frozen=True)
class ArtifactEntry:
    """One locally stored artifact as reported by Core's ``GET /v1/artifacts``.

    Every field comes from Core and may be absent (``None``) when Core did not
    report it. ``model_id`` groups artifacts logically; ``artifact_id`` and
    ``content_id`` identify one concrete, executable artifact. ``filename`` is
    never used as a substitute for ``artifact_id``.
    """

    model_id: Optional[str] = None
    artifact_id: Optional[str] = None
    content_id: Optional[str] = None
    format: Optional[str] = None
    backend: Optional[str] = None
    filename: Optional[str] = None
    quantization: Optional[str] = None
    size_bytes: Optional[int] = None
    state: Optional[str] = None
    message: Optional[str] = None
    chat_vulkan: VulkanChatDevice | None = None
    chat_restore_supported: bool = False
    chat_context: ChatContextProfiles | None = None
    openvino_chat_devices: tuple[str, ...] = ()
    split: ArtifactSplit | None = None
    execution_available: bool | None = None
    repository: str | None = None
    revision: str | None = None
    source_checksum: str | None = None
    gguf_chat: GGUFChatOffer | None = None

    @property
    def is_complete(self) -> bool:
        """Whether the artifact carries the minimum identity for selection."""
        return bool(self.model_id and self.filename)

    @property
    def has_executable_identity(self) -> bool:
        """Whether Core reported an executable artifact identity."""
        return self.execution_available is not False and bool(self.artifact_id or self.content_id)


@dataclass(frozen=True)
class ArtifactsResult:
    artifacts: Optional[tuple[ArtifactEntry, ...]] = None
    error: Optional[str] = None



def _is_str(value: Any) -> bool:
    return isinstance(value, str)


def _require_optional_string(value: Any, field: str, source: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ArtifactsError(
            f"campo '{field}' debe ser texto o nulo",
            technical_context={"field": field, "expected": "str|null", "received_type": type(value).__name__, "entry": source},
        )
    return value


def _require_optional_int(value: Any, field: str, source: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ArtifactsError(
            f"campo '{field}' debe ser un entero o nulo",
            technical_context={"field": field, "expected": "int|null (no bool)", "received_type": type(value).__name__, "entry": source},
        )
    return value


def parse_artifacts_response(body: Any) -> tuple[ArtifactEntry, ...]:
    """Validate and parse the JSON body of ``GET /v1/artifacts``.

    Core's ``GET /v1/artifacts`` returns an object ``{"artifacts": [...]}``
    whose value is the array of artifact objects. A bare array is also
    accepted (used by tests and alternative transports). Entries without a
    usable ``model_id`` or ``filename`` are skipped: Desktop cannot present or
    select an artifact it cannot identify. Unknown extra fields are ignored.
    """
    items: Any = body
    if isinstance(body, dict):
        artifacts = body.get("artifacts")
        if not isinstance(artifacts, list):
            raise ArtifactsError(
                "la respuesta de artefactos no tiene un formato válido",
                technical_context={
                    "expected": "dict con la clave 'artifacts' o una lista",
                    "received_type": type(body).__name__,
                },
            )
        items = artifacts
    if not isinstance(items, list):
        raise ArtifactsError(
            "la respuesta de artefactos no tiene un formato válido",
            technical_context={"expected": "list", "received_type": type(body).__name__},
        )
    entries: list[ArtifactEntry] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise ArtifactsError(
                "la respuesta de artefactos no tiene un formato válido",
                technical_context={"field": f"[{index}]", "expected": "object", "received_type": type(item).__name__},
            )
        model_id = _require_optional_string(item.get("model_id"), "model_id", item)
        filename = _require_optional_string(item.get("filename"), "filename", item)
        if not model_id or not filename:
            continue
        openvino_devices = item.get("openvino_chat_devices")
        entries.append(
            ArtifactEntry(
                model_id=model_id,
                artifact_id=_require_optional_string(item.get("artifact_id"), "artifact_id", item),
                content_id=_require_optional_string(item.get("content_id"), "content_id", item),
                format=_require_optional_string(item.get("format"), "format", item),
                backend=_require_optional_string(item.get("backend"), "backend", item),
                filename=filename,
                quantization=_require_optional_string(item.get("quantization"), "quantization", item),
                size_bytes=_require_optional_int(item.get("size_bytes"), "size_bytes", item),
                state=_require_optional_string(item.get("state"), "state", item),
                message=_require_optional_string(item.get("message"), "message", item),
                split=artifact_split(item),
                execution_available=artifact_execution(item),
                repository=_optional_text(item.get("repository")) or _optional_text(item.get("source")),
                revision=_optional_text(item.get("revision")),
                source_checksum=_optional_text(item.get("source_checksum")),
                chat_vulkan=_chat_vulkan(item.get("chat_vulkan")),
                gguf_chat=_gguf_chat(item.get("gguf_chat")),
                chat_restore_supported=item.get("chat_restore_supported") is True,
                chat_context=_chat_context(item.get("chat_context")),
                openvino_chat_devices=tuple(
                    device for device in ("CPU", "GPU")
                    if isinstance(openvino_devices, list) and device in openvino_devices
                ),
            )
        )
    return tuple(entries)


def fetch_artifacts(
    *,
    fetch: Optional[Callable[..., bytes]] = None,
    deadline: Optional[float] = None,
) -> ArtifactsResult:
    """Fetch and validate the local artifacts from Core's ``GET /v1/artifacts``.

    *fetch* is called as ``fetch(deadline=...)`` and must return raw bytes or
    raise. Defaults to stdlib urllib against the loopback URL.
    """
    if fetch is None:
        fetch = _urllib_fetch

    try:
        body = fetch(deadline=deadline)
    except TimeoutError:
        return ArtifactsResult(error="El plazo de consulta de artefactos ha expirado")
    except _UrllibHTTPError as exc:
        return ArtifactsResult(error=f"Error HTTP al consultar artefactos ({exc.code})")
    except _UrllibURLError:
        return ArtifactsResult(error="No se puede conectar con CastleArq Core")
    except Exception:
        return ArtifactsResult(error="No se puede conectar con CastleArq Core")

    try:
        import json

        decoded = json.loads(body.decode("utf-8"))
    except Exception:
        return ArtifactsResult(error="La respuesta de artefactos no tiene un formato válido")

    try:
        artifacts = parse_artifacts_response(decoded)
    except ArtifactsError:
        return ArtifactsResult(error="La respuesta de artefactos no tiene un formato válido")

    return ArtifactsResult(artifacts=artifacts)


def fetch_pilot_artifacts(*, deadline: Optional[float] = None) -> bytes:
    """Allow the private pilot's larger local identity check to finish."""
    return _urllib_fetch(deadline=deadline, request_timeout=30.0)


def _urllib_fetch(*, deadline: Optional[float] = None,
                  request_timeout: float = MAX_REQUEST_TIMEOUT_SECONDS) -> bytes:
    import time

    timeout = request_timeout
    if deadline is not None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("deadline expired")
        timeout = min(timeout, remaining)
    req = _urllib_request.Request(ARTIFACTS_URL, method="GET")
    with deb_transport.urlopen(req, timeout=timeout) as response:
        return response.read()


__all__ = [
    "ArtifactEntry",
    "ArtifactsError",
    "ArtifactsResult",
    "ARTIFACTS_URL",
    "fetch_artifacts",
    "parse_artifacts_response",
]
