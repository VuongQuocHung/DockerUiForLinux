"""Tests for `docker_ui.runtime.ssh_tunnel`."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

from docker_ui.runtime.base import RuntimeUnavailableError
from docker_ui.runtime.ssh_tunnel import build_command, open_ssh_tunnel

_LOCAL = Path("/tmp/api.sock")


class BuildCommandTests(unittest.TestCase):
    """Tests for `build_command`."""

    def test_full_url(self) -> None:
        """User, port, identity and remote path all reach ``ssh``."""
        command = build_command("ssh://me@MyHost:2222/run/p.sock", Path("/key"), _LOCAL, None)
        self.assertEqual(command[-2:], ["--", "MyHost"])
        for pair in (["-i", "/key"], ["-p", "2222"], ["-l", "me"]):
            position = command.index(pair[0])
            self.assertEqual(command[position : position + 2], pair)
        self.assertIn(f"{_LOCAL}:/run/p.sock", command)

    def test_default_socket(self) -> None:
        """A URL without a path uses the engine's default socket."""
        command = build_command("ssh://host", None, _LOCAL, "/var/run/docker.sock")
        self.assertIn(f"{_LOCAL}:/var/run/docker.sock", command)

    def test_host_key_checking_is_left_on(self) -> None:
        """The command never weakens host key verification."""
        command = build_command("ssh://host/s", None, _LOCAL, None)
        self.assertNotIn("StrictHostKeyChecking", " ".join(command))

    def test_rejects_unusable_urls(self) -> None:
        """Missing parts and option-like values are refused."""
        for url in ("ssh:///run/x.sock", "ssh://-oProxyCommand=x/s", "ssh://host", "ssh://h/a:b"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                build_command(url, None, _LOCAL, None)


class OpenSshTunnelTests(unittest.TestCase):
    """Tests for `open_ssh_tunnel`, with a stand-in for the ``ssh`` program."""

    def _open(self, script: str) -> str:
        def fake_command(
            url: str, identity: Path | None, local_socket: Path, default_socket: str | None
        ) -> list[str]:
            del url, identity, default_socket
            return [sys.executable, "-c", script, str(local_socket)]

        with mock.patch("docker_ui.runtime.ssh_tunnel.build_command", fake_command):
            tunnel = open_ssh_tunnel("ssh://host/s")
        socket_path = Path(tunnel.url.removeprefix("unix://"))
        self.assertTrue(socket_path.exists())
        tunnel.close()
        self.assertFalse(socket_path.parent.exists())
        return tunnel.url

    def test_opens_and_cleans_up(self) -> None:
        """The tunnel is ready once the socket appears, and closing removes it."""
        url = self._open("import sys, time; open(sys.argv[1], 'w'); time.sleep(60)")
        self.assertTrue(url.startswith("unix://"))

    def test_failure_reports_stderr(self) -> None:
        """An exiting ``ssh`` is reported with its message."""
        with self.assertRaisesRegex(RuntimeUnavailableError, "Host key verification failed"):
            self._open("import sys; sys.exit('Host key verification failed.')")

    def test_missing_identity(self) -> None:
        """A missing key file is reported before ``ssh`` starts."""
        with self.assertRaisesRegex(RuntimeUnavailableError, "identity file"):
            open_ssh_tunnel("ssh://host/s", Path("/no/such/key"))


if __name__ == "__main__":
    unittest.main()
