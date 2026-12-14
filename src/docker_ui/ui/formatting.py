"""Turn raw values into the text and geometry that views display."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime

_UNITS = ("B", "kB", "MB", "GB", "TB", "PB")


def human_size(size: float) -> str:
    """Format bytes with decimal units, as the Docker CLI does."""
    value = float(max(size, 0))
    unit = 0
    while value >= 1000 and unit < len(_UNITS) - 1:
        value /= 1000
        unit += 1
    return f"{value:.0f} {_UNITS[unit]}" if unit == 0 else f"{value:.1f} {_UNITS[unit]}"


def human_time(moment: datetime | None) -> str:
    """Format a timestamp in local time."""
    return "" if moment is None else moment.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def short_id(identifier: str) -> str:
    """Return the 12-character form of an object ID."""
    return identifier.removeprefix("sha256:")[:12]


def plural(count: int, noun: str) -> str:
    """Return ``"1 image"`` or ``"2 images"``."""
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def shares(values: Sequence[float]) -> list[float]:
    """Return each value's fraction of the total; all zeros for an empty total."""
    total = sum(max(value, 0) for value in values)
    if total <= 0:
        return [0.0 for _ in values]
    return [max(value, 0) / total for value in values]


def axis_maximum(values: Sequence[float], minimum: float = 1.0) -> float:
    """Return a round upper bound for a chart axis (1, 2 or 5 times 10^n)."""
    peak = max(max(values, default=0.0), minimum)
    magnitude = 10 ** math.floor(math.log10(peak))
    for factor in (1, 2, 5):
        if peak <= factor * magnitude:
            return float(factor * magnitude)
    return float(10 * magnitude)
