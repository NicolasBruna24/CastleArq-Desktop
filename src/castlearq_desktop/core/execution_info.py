# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Optional execution information accepted from CastleArq Core."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from math import isclose, isfinite
import re


def _positive_integer(value: object) -> int | None:
    return value if type(value) is int and 0 < value <= 2**53 else None


def positive_number(value: object, *, allow_zero: bool = False) -> float | None:
    if type(value) not in (int, float):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if isfinite(number) and (number > 0 or (allow_zero and number == 0)) else None


@dataclass(frozen=True)
class GenerationMetrics:
    generated_tokens: int | None
    generation_time_seconds: float | None
    generation_tokens_per_second: float | None
    source: str
    input_tokens: int | None = None
    ttft_seconds: float | None = None
    tpot_seconds: float | None = None
    inference_time_seconds: float | None = None
    request_time_seconds: float | None = None

    def to_payload(self) -> dict[str, object]:
        if self.source == "openvino_genai":
            return {**asdict(self), "requested_device": "CPU", "scope": "turn"}
        return {
            "generated_tokens": self.generated_tokens,
            "generation_time_seconds": self.generation_time_seconds,
            "generation_tokens_per_second": self.generation_tokens_per_second,
            "source": self.source,
        }

    @classmethod
    def from_payload(
        cls, raw: object, *, legacy_generated_tokens: object = None,
        openvino_device: str = "CPU", openvino_scope: str = "turn",
    ) -> GenerationMetrics | None:
        if isinstance(raw, Mapping) and raw.get("source") == "openvino_genai":
            if raw.get("requested_device") != openvino_device or raw.get("scope") != openvino_scope:
                return None
            def tokens(field: str) -> int | None:
                value = raw.get(field)
                return value if type(value) is int and 0 <= value <= 2**53 else None

            def number(field: str, *, allow_zero: bool = False) -> float | None:
                value = positive_number(raw.get(field), allow_zero=allow_zero)
                return value if value is not None and value <= 2**53 else None

            return cls(
                input_tokens=tokens("input_tokens"),
                generated_tokens=tokens("generated_tokens"),
                generation_time_seconds=number("generation_time_seconds", allow_zero=True),
                generation_tokens_per_second=number("generation_tokens_per_second"),
                ttft_seconds=number("ttft_seconds", allow_zero=True),
                tpot_seconds=number("tpot_seconds"),
                inference_time_seconds=number("inference_time_seconds", allow_zero=True),
                request_time_seconds=number("request_time_seconds", allow_zero=True),
                source="openvino_genai",
            )
        if not isinstance(raw, Mapping) or raw.get("source") not in ("llama_server_json", "llama_human_output"):
            count = _positive_integer(legacy_generated_tokens)
            return cls(count, None, None, "llama_server_json") if count is not None else None
        count = _positive_integer(raw.get("generated_tokens"))
        source = raw["source"]
        duration = positive_number(raw.get("generation_time_seconds")) if source == "llama_server_json" else None
        speed = positive_number(raw.get("generation_tokens_per_second"))
        # The server measures after prompt evaluation. The first token uses
        # the prompt's last logits, so the rate describes the remaining steps.
        if (
            count is None or count < 2
            or duration is None or speed is None or not isclose(speed, (count - 1) / duration, rel_tol=1e-6)
        ):
            speed = None
        if count is None and duration is None:
            return None
        return cls(count, duration, speed, source)


def _short_text(value: object) -> str | None:
    return value if isinstance(value, str) and 0 < len(value.strip()) <= 150 else None


@dataclass(frozen=True)
class ChatExecutionEvidence:
    engine: str | None
    requested_device: str | None
    acceleration: str | None
    observed_device: str | None
    pci_bdf: str | None
    offloaded_layers: int | None
    total_layers: int | None

    @classmethod
    def from_payload(cls, raw: object) -> ChatExecutionEvidence | None:
        if not isinstance(raw, Mapping) or raw.get("source") != "runtime_load_observation":
            return None
        device = raw.get("device")
        identifier = _short_text(device.get("identifier")) if isinstance(device, Mapping) else None
        pci = raw.get("physical_identity")
        bdf = _short_text(pci.get("pci_bdf")) if isinstance(pci, Mapping) and pci.get("status") == "verified" else None
        if bdf is not None and re.fullmatch(r"[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]", bdf) is None:
            bdf = None
        mode = raw.get("acceleration")
        observed = None
        if mode == "CPU" and identifier == "CPU":
            observed, bdf = "CPU", None
        elif mode == "Vulkan" and bdf and identifier and re.fullmatch(r"Vulkan[0-9]+", identifier):
            observed = _short_text(device.get("name")) or identifier
        acceleration = mode if observed is not None else None
        loaded = total = None
        offload = raw.get("offload")
        if acceleration == "Vulkan" and isinstance(offload, Mapping):
            count = _positive_integer(offload.get("layers_offloaded"))
            size = _positive_integer(offload.get("layers_total"))
            if count is not None and size is not None and (
                (offload.get("status") == "full" and count == size)
                or (offload.get("status") == "partial" and count < size)
            ):
                loaded, total = count, size
        return cls(_short_text(raw.get("engine")), _short_text(raw.get("requested_device")),
                   acceleration, observed, bdf if observed else None, loaded, total)
