"""Application-wide settings: not per-connection, persisted across runs.

Stored as a small JSON file under the XDG config directory
(https://specifications.freedesktop.org/basedir/latest/). Connections and
registries have their own stores; this module only covers the three
settings described under "Settings module" in ``REQUIREMENTS.md``.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import Any

_LOGGER = logging.getLogger(__name__)

SETTINGS_FILE_NAME = "settings.json"
_DIR_MODE = 0o700
_FILE_MODE = 0o600


@dataclass(frozen=True, slots=True)
class Settings:
    """The three persisted, app-wide preferences.

    Attributes:
        run_in_background: keep the app shell on the top bar, and background
            tasks running, after the main window is closed.
        autostart: write a user autostart entry that launches the app on
            login.
        notifications: send GNOME notifications for background tasks.
    """

    run_in_background: bool = True
    autostart: bool = False
    notifications: bool = True

    def to_dict(self) -> dict[str, bool]:
        """Return a JSON-serializable representation."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Settings:
        """Build a `Settings`, ignoring unknown or invalid keys.

        A key that is missing, or whose value is not a ``bool``, falls back
        to that field's default instead of raising.
        """
        valid_names = {field.name for field in fields(cls)}
        kwargs: dict[str, bool] = {
            name: data[name] for name in valid_names if isinstance(data.get(name), bool)
        }
        return cls(**kwargs)


def get_config_dir() -> Path:
    """Return the directory that holds the application's config files.

    Uses ``$XDG_CONFIG_HOME/docker-ui`` when ``XDG_CONFIG_HOME`` is set to
    an absolute path, and ``~/.config/docker-ui`` otherwise (unset, empty,
    or a relative value all fall back), per
    https://specifications.freedesktop.org/basedir/latest/.
    """
    xdg_config_home = os.environ.get("XDG_CONFIG_HOME", "")
    base = Path(xdg_config_home) if xdg_config_home else None
    if base is None or not base.is_absolute():
        base = Path.home() / ".config"
    return base / "docker-ui"


def get_settings_path() -> Path:
    """Return the path of the settings JSON file."""
    return get_config_dir() / SETTINGS_FILE_NAME


class SettingsStore:
    """Loads and persists `Settings`, logging every change.

    Not thread-safe by itself: the settings dialog runs on the GTK main
    thread, so no locking is needed here.
    """

    def __init__(self, path: Path | None = None) -> None:
        """Load settings from `path` (or the default location) right away."""
        self._path = path if path is not None else get_settings_path()
        self._settings = self._read()

    @property
    def settings(self) -> Settings:
        """Return the currently loaded settings."""
        return self._settings

    def update(self, **changes: bool) -> Settings:
        """Apply the given field changes, persist them, and log each one.

        Args:
            **changes: new values for one or more `Settings` fields.

        Returns:
            The updated, now-persisted `Settings`.
        """
        updated = replace(self._settings, **changes)
        self._settings = updated
        self._write()
        for name, value in changes.items():
            _LOGGER.info("Setting %s changed to %s", name, value)
        return self._settings

    def _read(self) -> Settings:
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return Settings()
        except OSError:
            _LOGGER.error("Could not read settings file at %s", self._path, exc_info=True)
            return Settings()
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            _LOGGER.error("Settings file at %s is not valid JSON", self._path)
            return Settings()
        if not isinstance(data, dict):
            _LOGGER.error("Settings file at %s does not contain a JSON object", self._path)
            return Settings()
        return Settings.from_dict(data)

    def _write(self) -> None:
        directory = self._path.parent
        directory.mkdir(parents=True, exist_ok=True)
        os.chmod(directory, _DIR_MODE)
        tmp_path = self._path.with_name(self._path.name + ".tmp")
        tmp_path.write_text(json.dumps(self._settings.to_dict(), indent=2) + "\n", encoding="utf-8")
        os.chmod(tmp_path, _FILE_MODE)
        tmp_path.replace(self._path)
