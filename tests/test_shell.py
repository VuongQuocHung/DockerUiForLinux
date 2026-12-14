"""The tray menu and the autostart entry."""

import tempfile
import unittest
from pathlib import Path

from docker_ui.autostart import desktop_entry, set_autostart
from docker_ui.shell import CATEGORY, ITEM_ID, TRAY_ICON_DIRECTORY, menu_items


class MenuTests(unittest.TestCase):
    """The menu has exactly three entries."""

    def test_status_line(self) -> None:
        """It names the focused connection, or says there is none."""
        status, show, leave = menu_items("")
        self.assertEqual((status.label, status.enabled), ("Not connected", False))
        self.assertEqual((show.label, leave.label), ("Open Main Window", "Quit"))
        self.assertEqual(menu_items("my_host")[0].label, "my__host")

    def test_identity(self) -> None:
        """The item's id, category and icon are the documented ones."""
        self.assertEqual((ITEM_ID, CATEGORY), ("docker-ui", "ApplicationStatus"))
        self.assertTrue((TRAY_ICON_DIRECTORY / f"{ITEM_ID}.svg").is_file())


class AutostartTests(unittest.TestCase):
    """The ``.desktop`` file."""

    def test_exec_is_quoted(self) -> None:
        """Spaces and special characters survive."""
        entry = desktop_entry(["/opt/My Apps/docker-ui", "50%", 'a"b'])
        self.assertIn('Exec="/opt/My Apps/docker-ui" 50%% "a\\\\"b"\n', entry)

    def test_write_and_remove(self) -> None:
        """Turning it off deletes the file, twice without error."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "autostart" / "docker-ui.desktop"
            set_autostart(True, path)
            self.assertIn("Type=Application", path.read_text(encoding="utf-8"))
            set_autostart(False, path)
            set_autostart(False, path)
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
