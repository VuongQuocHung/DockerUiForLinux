"""``key=value`` lists as the user types them."""

from __future__ import annotations

import shlex


def parse_pairs(text: str, what: str = "label") -> tuple[tuple[str, str], ...]:
    """Read space-separated ``key=value`` pairs, with shell quoting.

    Raises:
        ValueError: a pair is malformed.
    """
    pairs = []
    for item in shlex.split(text):
        key, equals, value = item.partition("=")
        if not equals or not key:
            raise ValueError(f"Write each {what} as key=value")
        pairs.append((key, value))
    return tuple(pairs)
