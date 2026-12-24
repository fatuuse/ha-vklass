"""Reading the integration's options."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def bounded_option(
    options: Mapping[str, Any], key: str, limits: tuple[int, int, int]
) -> int:
    """An integer option within its limits, or its default when unset or not a number."""
    default, low, high = limits
    try:
        value = int(options.get(key, default))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))
