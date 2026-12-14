"""The release tag rules and the packaged file's environment."""

import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from docker_ui.bundle import system_environment

_SCRIPT = Path(__file__).parent.parent / "scripts" / "check_tag.py"
_SPEC = importlib.util.spec_from_file_location("check_tag", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
check_tag = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(check_tag)


class TagTests(unittest.TestCase):
    """Only annotated ``vX.Y.Z`` tags on main are released."""

    def test_names(self) -> None:
        """The examples of the requirements."""
        for name in ("v0.1.0", "v1.4.2", "v10.0.0"):
            self.assertTrue(check_tag.is_release_name(name), name)
        for name in ("v1.2", "v1.2.3-rc1", "v01.2.3", "1.2.3", "v1.2.3\n", "x1.2.3"):
            self.assertFalse(check_tag.is_release_name(name), name)

    def test_repository(self) -> None:
        """Lightweight tags and tags off main are refused."""
        with tempfile.TemporaryDirectory() as directory:
            repository = Path(directory)

            def git(*arguments: str) -> None:
                identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
                subprocess.run(
                    ["git", "-C", directory, *identity, *arguments],
                    check=True,
                    capture_output=True,
                )

            git("init", "-q", "-b", "main")
            git("commit", "-q", "--allow-empty", "-m", "one")
            git("tag", "-a", "-m", "release", "v1.0.0")
            git("tag", "v1.0.1")
            git("switch", "-q", "-c", "other")
            git("commit", "-q", "--allow-empty", "-m", "two")
            git("tag", "-a", "-m", "release", "v1.1.0")

            self.assertEqual(check_tag.check_tag("v1.0.0", repository, "main"), "")
            self.assertIn("annotated", check_tag.check_tag("v1.0.1", repository, "main"))
            self.assertIn("main", check_tag.check_tag("v1.1.0", repository, "main"))


class EnvironmentTests(unittest.TestCase):
    """System programs do not see the bundled libraries."""

    def test_library_path_is_restored(self) -> None:
        """Only the packaged file changes the environment."""
        environ = {"LD_LIBRARY_PATH": "/tmp/_MEI", "LD_LIBRARY_PATH_ORIG": "/opt/lib"}
        self.assertEqual(system_environment(environ), environ)
        with mock.patch("sys.frozen", True, create=True):
            self.assertEqual(system_environment(environ), {"LD_LIBRARY_PATH": "/opt/lib"})
            self.assertEqual(system_environment({"LD_LIBRARY_PATH": "/tmp/_MEI"}), {})


if __name__ == "__main__":
    unittest.main()
