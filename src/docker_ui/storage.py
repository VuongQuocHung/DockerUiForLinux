"""Small JSON files in the user's config directory.

Writes are atomic and only the current user can read them. Locations follow
https://specifications.freedesktop.org/basedir/latest/.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

_LOGGER = logging.getLogger(__name__)
_DIR_MODE = 0o700
_FILE_MODE = 0o600


def get_config_dir() -> Path:
    """Return ``$XDG_CONFIG_HOME/docker-ui``, defaulting to ``~/.config/docker-ui``.

    An unset, empty or relative ``XDG_CONFIG_HOME`` falls back to the default.
    """
    xdg_config_home = os.environ.get("XDG_CONFIG_HOME", "")
    base = Path(xdg_config_home) if xdg_config_home else None
    if base is None or not base.is_absolute():
        base = Path.home() / ".config"
    return base / "docker-ui"


def read_json_object(path: Path) -> dict[str, object]:
    """Return the JSON object stored at `path`.

    A missing, unreadable or malformed file yields an empty object; the latter
    two are logged.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        _LOGGER.error("Could not read %s", path, exc_info=True)
        return {}
    if not isinstance(data, dict):
        _LOGGER.error("%s does not contain a JSON object", path)
        return {}
    return data


def write_json_object(path: Path, data: dict[str, object]) -> None:
    """Atomically replace `path` with `data`, readable by its owner only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, _DIR_MODE)
    temporary = path.with_name(path.name + ".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, _FILE_MODE)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")
    os.chmod(temporary, _FILE_MODE)
    temporary.replace(path)
