"""Tests for `docker_ui.runtime.detect`."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from docker_ui.runtime.base import RuntimeKind, RuntimeMode
from docker_ui.runtime.detect import DetectedRuntime, detect_runtimes


class DetectRuntimesTests(unittest.TestCase):
    """Tests for `detect_runtimes` against a temporary filesystem tree."""

    def setUp(self) -> None:
        """Create an empty root, home and runtime directory."""
        tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self._root = base / "root"
        self._home = base / "home"
        self._runtime_dir = base / "xdg"

    def _touch(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    def _detect(self) -> tuple[DetectedRuntime, ...]:
        environ = {"XDG_RUNTIME_DIR": str(self._runtime_dir)}
        return detect_runtimes(environ, self._home, self._root)

    def test_nothing_installed(self) -> None:
        """An empty system has no runtimes."""
        self.assertEqual(self._detect(), ())

    def test_running_sockets_are_found(self) -> None:
        """Each existing socket produces a running entry."""
        self._touch(self._root / "run/docker.sock")
        self._touch(self._runtime_dir / "podman/podman.sock")
        found = self._detect()
        self.assertEqual(
            [(item.kind, item.mode, item.running) for item in found],
            [
                (RuntimeKind.DOCKER, RuntimeMode.ROOTFUL, True),
                (RuntimeKind.PODMAN, RuntimeMode.ROOTLESS, True),
            ],
        )
        self.assertEqual(found[1].url, f"unix://{self._runtime_dir}/podman/podman.sock")

    def test_installed_but_stopped_unit_is_listed(self) -> None:
        """A unit without a socket can still be started."""
        self._touch(self._root / "usr/lib/systemd/system/podman.socket")
        results = self._detect()
        self.assertEqual(len(results), 1)
        found = results[0]
        self.assertEqual(
            (found.kind, found.mode, found.unit, found.running),
            (RuntimeKind.PODMAN, RuntimeMode.ROOTFUL, "podman.socket", False),
        )

    def test_user_unit_in_home_marks_rootless_docker(self) -> None:
        """Rootless Docker's unit lives under the home directory."""
        self._touch(self._home / ".config/systemd/user/docker.service")
        results = self._detect()
        self.assertEqual(len(results), 1)
        found = results[0]
        self.assertEqual((found.kind, found.mode), (RuntimeKind.DOCKER, RuntimeMode.ROOTLESS))

    def test_docker_socket_linked_to_podman_is_ignored(self) -> None:
        """The podman-docker shim must not create a Docker profile."""
        target = self._root / "run/podman/podman.sock"
        self._touch(target)
        (self._root / "run/docker.sock").symlink_to(target)
        found = self._detect()
        self.assertEqual([item.kind for item in found], [RuntimeKind.PODMAN])

    def test_relative_runtime_dir_is_ignored(self) -> None:
        """Without an absolute XDG_RUNTIME_DIR there is no rootless socket."""
        found = detect_runtimes({"XDG_RUNTIME_DIR": "relative"}, self._home, self._root)
        self.assertEqual(found, ())


if __name__ == "__main__":
    unittest.main()
