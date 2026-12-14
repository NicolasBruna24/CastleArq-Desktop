# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Compact labels for optional generation metrics."""

from castlearq_desktop.core.execution_info import GenerationMetrics


def format_generation_metrics(metrics: GenerationMetrics | None) -> str:
    unknown = "No disponible"
    if metrics is not None and metrics.source == "openvino_genai":
        def format_value(value, unit=""):
            return f"{value:.3g}{unit}" if value is not None else unknown

        ttft_ms = metrics.ttft_seconds * 1000 if metrics.ttft_seconds is not None else None
        values = [
            "OpenVINO GenAI",
            f"Tokens de entrada (SDK): {metrics.input_tokens if metrics.input_tokens is not None else unknown}",
            f"Tokens generados: {metrics.generated_tokens if metrics.generated_tokens is not None else unknown}",
            f"TTFT (SDK): {format_value(ttft_ms, ' ms')}",
            f"Decodificación: {format_value(metrics.generation_tokens_per_second, ' tokens/s')}",
            f"Generación (SDK): {format_value(metrics.generation_time_seconds, ' s')}",
            f"Solicitud (Core): {format_value(metrics.request_time_seconds, ' s')}",
        ]
        if metrics.tpot_seconds is not None:
            values.append(f"TPOT: {format_value(metrics.tpot_seconds * 1000, ' ms/token')}")
        if metrics.inference_time_seconds is not None:
            values.append(f"Inferencia (SDK): {format_value(metrics.inference_time_seconds, ' s')}")
        return " · ".join(values)

    count = metrics.generated_tokens if metrics else None
    duration = metrics.generation_time_seconds if metrics else None
    rate = metrics.generation_tokens_per_second if metrics else None
    count_text = str(count) if count is not None else unknown
    duration_text = f"{duration:.3g} s" if duration is not None else unknown
    rate_text = f"{rate:.3g} tokens/s" if rate is not None else unknown
    return f"Tokens generados: {count_text} · Tiempo de generación: {duration_text} · Decodificación: {rate_text}"
