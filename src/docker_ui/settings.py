"""Application-wide settings: not per-connection, persisted across runs.

Stored as a small JSON file under the XDG config directory
(https://specifications.freedesktop.org/basedir/latest/). Connections and
registries have their own stores; this module only covers the three
settings described under "Settings module" in ``REQUIREMENTS.md``.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path

from docker_ui.storage import get_config_dir, read_json_object, write_json_object

_LOGGER = logging.getLogger(__name__)

SETTINGS_FILE_NAME = "settings.json"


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
    def from_dict(cls, data: Mapping[str, object]) -> Settings:
        """Build a `Settings`, ignoring unknown or invalid keys.

        A key that is missing, or whose value is not a ``bool``, falls back
        to that field's default instead of raising.
        """
        valid_names = {field.name for field in fields(cls)}
        kwargs: dict[str, bool] = {}
        for name in valid_names:
            value = data.get(name)
            if isinstance(value, bool):
                kwargs[name] = value
        return cls(**kwargs)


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
        return Settings.from_dict(read_json_object(self._path))

    def _write(self) -> None:
        write_json_object(self._path, dict(self._settings.to_dict()))
