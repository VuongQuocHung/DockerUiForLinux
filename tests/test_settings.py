"""Tests for `docker_ui.settings`."""

from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from docker_ui.settings import Settings, SettingsStore, get_settings_path
from docker_ui.storage import get_config_dir


class SettingsTests(unittest.TestCase):
    """Tests for the `Settings` dataclass."""

    def test_defaults_match_requirements(self) -> None:
        """run_in_background and notifications default on, autostart off."""
        settings = Settings()
        self.assertTrue(settings.run_in_background)
        self.assertFalse(settings.autostart)
        self.assertTrue(settings.notifications)

    def test_round_trips_through_dict(self) -> None:
        """to_dict() followed by from_dict() reproduces the same value."""
        settings = Settings(run_in_background=False, autostart=True, notifications=False)
        self.assertEqual(Settings.from_dict(settings.to_dict()), settings)

    def test_from_dict_ignores_unknown_keys(self) -> None:
        """An unrecognized key is ignored instead of raising."""
        settings = Settings.from_dict({"run_in_background": False, "unknown": "x"})
        self.assertFalse(settings.run_in_background)

    def test_from_dict_falls_back_on_wrong_type(self) -> None:
        """A non-bool value for a known key falls back to the default."""
        settings = Settings.from_dict({"autostart": "yes"})
        self.assertEqual(settings, Settings())


class GetConfigDirTests(unittest.TestCase):
    """Tests for `get_config_dir`'s XDG fallback rules."""

    def test_uses_xdg_config_home_when_absolute(self) -> None:
        """An absolute `XDG_CONFIG_HOME` is used as-is."""
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/tmp/xdg-config"}, clear=False):
            self.assertEqual(get_config_dir(), Path("/tmp/xdg-config/docker-ui"))

    def test_falls_back_when_xdg_config_home_relative(self) -> None:
        """A relative `XDG_CONFIG_HOME` falls back to `~/.config`."""
        with (
            tempfile.TemporaryDirectory() as home,
            mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "relative"}, clear=False),
            mock.patch.object(Path, "home", return_value=Path(home)),
        ):
            expected = Path(home) / ".config" / "docker-ui"
            self.assertEqual(get_config_dir(), expected)


class GetSettingsPathTests(unittest.TestCase):
    """Tests for `get_settings_path`."""

    def test_joins_config_dir_and_file_name(self) -> None:
        """The settings path is the config dir plus `settings.json`."""
        with mock.patch(
            "docker_ui.settings.get_config_dir",
            return_value=Path("/tmp/xdg-config/docker-ui"),
        ):
            self.assertEqual(get_settings_path(), Path("/tmp/xdg-config/docker-ui/settings.json"))


class SettingsStoreTests(unittest.TestCase):
    """Tests for `SettingsStore` load and save behaviour."""

    def setUp(self) -> None:
        """Use a settings file under a throwaway directory."""
        self._tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self._tmp.cleanup)
        self._path = Path(self._tmp.name) / "config" / "settings.json"

    def test_missing_file_yields_defaults(self) -> None:
        """Loading with no settings file on disk yields defaults."""
        store = SettingsStore(self._path)
        self.assertEqual(store.settings, Settings())

    def test_update_persists_and_is_visible_to_a_new_store(self) -> None:
        """A change made through `update` survives a fresh load."""
        store = SettingsStore(self._path)
        store.update(autostart=True)
        reloaded = SettingsStore(self._path)
        self.assertTrue(reloaded.settings.autostart)

    def test_update_logs_each_changed_field(self) -> None:
        """Each changed field is logged with its new value."""
        store = SettingsStore(self._path)
        with self.assertLogs("docker_ui.settings", level="INFO") as captured:
            store.update(notifications=False)
        self.assertTrue(any("notifications" in line for line in captured.output))

    def test_written_file_has_restrictive_permissions(self) -> None:
        """The settings file is only readable and writable by its owner."""
        store = SettingsStore(self._path)
        store.update(autostart=True)
        mode = stat.S_IMODE(self._path.stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_corrupt_json_falls_back_to_defaults(self) -> None:
        """Invalid JSON on disk is treated as if no file existed."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text("{not json", encoding="utf-8")
        store = SettingsStore(self._path)
        self.assertEqual(store.settings, Settings())

    def test_non_object_json_falls_back_to_defaults(self) -> None:
        """A JSON value that is not an object is treated as invalid."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
        store = SettingsStore(self._path)
        self.assertEqual(store.settings, Settings())


if __name__ == "__main__":
    unittest.main()
