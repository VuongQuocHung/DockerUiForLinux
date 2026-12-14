"""The user's autostart entry.

See https://specifications.freedesktop.org/autostart/latest/ and, for the
quoting of ``Exec``, https://specifications.freedesktop.org/desktop-entry/latest/.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from docker_ui.storage import get_config_dir

FILE_NAME = "docker-ui.desktop"
_RESERVED = set(" \t\n\"'\\><~|&;$*?#()`")


def autostart_path() -> Path:
    """Return ``$XDG_CONFIG_HOME/autostart/docker-ui.desktop``."""
    return get_config_dir().parent / "autostart" / FILE_NAME


def launch_command() -> tuple[str, ...]:
    """Return how to start this installation again."""
    if getattr(sys, "frozen", False):  # the packaged single file
        return (sys.executable,)
    return (sys.executable, "-m", "docker_ui")


def _quote(argument: str) -> str:
    if _RESERVED.intersection(argument):
        for char in ("\\", '"', "`", "$"):
            argument = argument.replace(char, "\\" + char)
        argument = f'"{argument}"'
    return argument.replace("%", "%%")


def desktop_entry(command: Sequence[str]) -> str:
    """Return the content of the autostart file."""
    # The value is a "string", where a backslash is written twice.
    line = " ".join(map(_quote, command)).replace("\\", "\\\\")
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Docker UI\n"
        "Comment=Manage Docker and Podman\n"
        f"Exec={line}\n"
        "Icon=docker-ui\n"
        "Terminal=false\n"
    )


def set_autostart(enabled: bool, path: Path | None = None) -> None:
    """Write or remove the autostart file.

    Raises:
        OSError: the file cannot be changed.
    """
    path = path or autostart_path()
    if not enabled:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(desktop_entry(launch_command()), encoding="utf-8")
