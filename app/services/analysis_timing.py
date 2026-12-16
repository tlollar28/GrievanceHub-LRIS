"""Development timing logs for the live Analysis workflow."""

from __future__ import annotations

import logging
from time import perf_counter

from app.settings import get_settings


logger = logging.getLogger("uvicorn.error")


def timing_enabled() -> bool:
    return get_settings().analysis_timing_enabled


def started() -> float:
    return perf_counter()


def record(stage: str, start: float, **context: object) -> float:
    elapsed_ms = round((perf_counter() - start) * 1000, 2)
    if timing_enabled():
        details = " ".join(
            f"{key}={value}"
            for key, value in context.items()
            if value is not None
        )
        logger.info(
            "analysis_timing stage=%s duration_ms=%.2f%s",
            stage,
            elapsed_ms,
            f" {details}" if details else "",
        )
    return elapsed_ms
