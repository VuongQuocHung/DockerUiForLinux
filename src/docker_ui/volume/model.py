"""Volume names."""

from __future__ import annotations

import re

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]+$")


def check_name(name: str, optional: bool = False) -> str:
    """Return the stripped name if the engines accept it.

    Raises:
        ValueError: the name is missing or has other characters.
    """
    text = name.strip()
    if optional and not text:
        return ""
    if not _NAME.match(text):
        raise ValueError("A volume name needs two or more letters, digits, “_”, “.” or “-”")
    return text
