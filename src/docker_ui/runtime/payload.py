"""Typed access to the untyped JSON objects the SDKs return.

The daemons' responses are plain dictionaries. These helpers check types at
that boundary, so ``Any`` does not spread into the adapters. A missing or
mistyped value yields the empty value of the requested type.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime


def mapping(data: object, *keys: str) -> Mapping[str, object]:
    """Return the object found by following `keys`, or an empty mapping."""
    value = _walk(data, keys)
    return value if isinstance(value, Mapping) else {}


def sequence(data: object, *keys: str) -> Sequence[object]:
    """Return the array found by following `keys`, or an empty sequence."""
    value = _walk(data, keys)
    return value if isinstance(value, list | tuple) else ()


def text(data: object, *keys: str) -> str:
    """Return the string found by following `keys`, or ``""``."""
    value = _walk(data, keys)
    return value if isinstance(value, str) else ""


def integer(data: object, *keys: str) -> int:
    """Return the number found by following `keys` as an int, or 0."""
    value = _walk(data, keys)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0
    return int(value)


def optional_integer(data: object, *keys: str) -> int | None:
    """Return the number found by following `keys`, or None if absent."""
    return None if _walk(data, keys) is None else integer(data, *keys)


def boolean(data: object, *keys: str) -> bool:
    """Return the boolean found by following `keys`, or False."""
    return _walk(data, keys) is True


def timestamp(value: object) -> datetime | None:
    """Convert Unix seconds or an RFC 3339 string to an aware datetime."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value, tz=UTC)
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _walk(data: object, keys: tuple[str, ...]) -> object:
    for key in keys:
        if not isinstance(data, Mapping):
            return None
        data = data.get(key)
    return data
