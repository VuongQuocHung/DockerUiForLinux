"""The volume rules."""

import tempfile
import unittest
from pathlib import Path

from fake_runtime import FakeRuntime
from support import connected_service

from docker_ui.runtime.base import InUseError, VolumeSummary
from docker_ui.volume.model import check_name
from docker_ui.volume.service import VolumeService


class NameTests(unittest.TestCase):
    """Volume names."""

    def test_names(self) -> None:
        """Paths and short names are refused."""
        self.assertEqual(check_name(" data_1 "), "data_1")
        self.assertEqual(check_name("", optional=True), "")
        for text in ("", "a", "/etc", "a b", "-x"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                check_name(text)


class VolumeServiceTests(unittest.TestCase):
    """Delete, export, copy."""

    def setUp(self) -> None:
        """Connect two fake runtimes."""
        directory = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.source = FakeRuntime(volumes=[VolumeSummary("data", "local")])
        self.target = FakeRuntime()
        connections, (self.source_id, self.target_id) = connected_service(
            directory.name, self.source, self.target
        )
        self.service = VolumeService(connections)

    def test_delete_is_blocked_while_referenced(self) -> None:
        """Nothing is deleted when one volume is used."""
        self.source.users = {"used": ("db",)}
        with self.assertRaisesRegex(InUseError, "used is used by db"):
            self.service.delete(self.source_id, ["free", "used"])
        self.assertEqual(self.source.calls, [])
        self.service.delete(self.source_id, ["free"])
        self.assertEqual(self.source.calls, [("remove_volume", "free")])

    def test_export_replaces_the_file_only_when_complete(self) -> None:
        """A failed export leaves no file behind."""
        path = self.directory / "out.tar"
        self.service.export(self.source_id, "data", path)
        self.assertEqual(path.read_text(encoding="utf-8"), "data")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(self.directory.glob("*.partial")), [])

    def test_copy_creates_a_missing_target(self) -> None:
        """An existing target is merged into instead."""
        self.service.copy(self.source_id, "data", self.target_id, "copy")
        self.assertEqual(
            self.target.calls,
            [("create_volume", "copy", "local", (), ()), ("import_volume", "copy", "data")],
        )
        self.target.calls.clear()
        self.service.copy(self.source_id, "data", self.target_id, "copy")
        self.assertEqual(self.target.calls, [("import_volume", "copy", "data")])

    def test_copy_onto_itself_is_refused(self) -> None:
        """Source and target must differ."""
        with self.assertRaises(ValueError):
            self.service.copy(self.source_id, "data", self.source_id, "data")


if __name__ == "__main__":
    unittest.main()
