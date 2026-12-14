"""Tests for the connection package."""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from fake_runtime import FakeRuntime

from docker_ui.connection.model import Connection
from docker_ui.connection.service import ConnectionService, describe
from docker_ui.connection.store import ConnectionStore
from docker_ui.connection.systemd import BusError, SystemdUnitController
from docker_ui.runtime.base import (
    ContainerRuntimeError,
    Endpoint,
    NotFoundError,
    PermissionRequiredError,
    RuntimeKind,
    RuntimeMode,
    RuntimeUnavailableError,
    TlsConfig,
)
from docker_ui.runtime.detect import DetectedRuntime

_DOCKER = RuntimeKind.DOCKER
_ROOTFUL = RuntimeMode.ROOTFUL
_SOCKET = "unix:///run/docker.sock"


class ModelTests(unittest.TestCase):
    """Tests for `Connection`."""

    def test_scope(self) -> None:
        """A local profile shows its mode, any other one that it is remote."""
        for endpoint, mode, wanted in (
            (_SOCKET, _ROOTFUL, "rootful"),
            ("unix:///run/user/1000/podman/podman.sock", RuntimeMode.ROOTLESS, "rootless"),
            ("tcp://h:1", _ROOTFUL, "remote"),
            ("ssh://user@h/run/docker.sock", RuntimeMode.ROOTLESS, "remote"),
        ):
            with self.subTest(endpoint=endpoint):
                self.assertEqual(Connection(_DOCKER, mode, endpoint).scope, wanted)

    def test_generated_name_and_initials(self) -> None:
        """A blank name is built from the runtime and endpoint."""
        local = Connection(_DOCKER, _ROOTFUL, _SOCKET)
        remote = Connection(_DOCKER, _ROOTFUL, "ssh://me@server/x.sock")
        self.assertEqual(local.display_name, "Docker @ /run/docker.sock")
        self.assertEqual(remote.display_name, "Docker @ server")
        self.assertEqual(local.initials, "Do")
        self.assertEqual(replace(local, name="my lab").initials, "My")

    def test_invalid_profiles(self) -> None:
        """Endpoints that cannot work are rejected."""
        for url in ("tcp://host", "unix://relative", "ssh:///path", "ftp://x"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                Connection(_DOCKER, _ROOTFUL, url)

    def test_round_trip(self) -> None:
        """Every field survives serialization."""
        original = Connection(
            _DOCKER,
            _ROOTFUL,
            "tcp://host:2376",
            name="n",
            description="d",
            tls=TlsConfig(Path("/ca"), Path("/c"), Path("/k"), skip_verify=True),
            autostart=True,
            autoconnect=False,
            enabled=False,
        )
        self.assertEqual(Connection.from_dict(original.to_dict()), original)

    def test_log_line_names_the_profile(self) -> None:
        """Log lines carry id, name, runtime, mode and endpoint."""
        line = describe(Connection(_DOCKER, _ROOTFUL, _SOCKET, id="abc"))
        for part in ("id=abc", "runtime=docker", "mode=rootful", _SOCKET):
            self.assertIn(part, line)


class _Units:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple[str, str, bool]] = []
        self.error = error

    def start(self, unit: str, user: bool) -> None:
        """Record a start."""
        self.calls.append(("start", unit, user))
        if self.error:
            raise self.error

    def stop(self, unit: str, user: bool) -> None:
        """Record a stop."""
        self.calls.append(("stop", unit, user))
        if self.error:
            raise self.error


class ServiceTests(unittest.TestCase):
    """Tests for `ConnectionService` and `ConnectionStore`."""

    def setUp(self) -> None:
        """Build a service with fake collaborators."""
        tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(tmp.cleanup)
        self._path = Path(tmp.name) / "connections.json"
        self._units = _Units()
        self._runtime = FakeRuntime()
        self._connect_error: Exception | None = None
        self._service = self._new_service()

    def _new_service(self) -> ConnectionService:
        def connector(endpoint: Endpoint) -> FakeRuntime:
            del endpoint
            if self._connect_error:
                raise self._connect_error
            return self._runtime

        found = DetectedRuntime(_DOCKER, _ROOTFUL, _SOCKET, "docker.service", True)
        return ConnectionService(
            ConnectionStore(self._path),
            self._units,
            connector=connector,
            detector=lambda: (found,),
        )

    def test_discover_adds_once_and_respects_deletion(self) -> None:
        """A detected runtime is added once, and not again after deletion."""
        (added,) = self._service.discover()
        self.assertEqual(self._service.discover(), ())
        self._service.delete(added.id)
        self.assertEqual(self._new_service().discover(), ())

    def test_profiles_persist(self) -> None:
        """A second service sees saved profiles with the same id."""
        profile = Connection(_DOCKER, _ROOTFUL, _SOCKET, name="a")
        self._service.add(profile)
        self._service.update(replace(profile, name="b"))
        (loaded,) = self._new_service().connections()
        self.assertEqual((loaded.id, loaded.name), (profile.id, "b"))

    def test_connect_and_disable(self) -> None:
        """Disabling closes the session and blocks reconnecting."""
        (profile,) = self._service.discover()
        self.assertIs(self._service.connect(profile.id), self._runtime)
        self.assertEqual(self._service.info(profile.id).server_version, "1.0")
        self._service.set_enabled(profile.id, False)
        self.assertTrue(self._runtime.closed)
        self.assertIsNone(self._service.runtime(profile.id))
        with self.assertRaises(ContainerRuntimeError):
            self._service.connect(profile.id)

    def test_failed_connection_is_logged(self) -> None:
        """A failure is logged with the profile and re-raised."""
        (profile,) = self._service.discover()
        self._connect_error = RuntimeUnavailableError("down")
        with (
            self.assertLogs("docker_ui.connection.service", "WARNING") as logs,
            self.assertRaises(RuntimeUnavailableError),
        ):
            self._service.connect(profile.id)
        self.assertIn(profile.id, logs.output[0])
        with self.assertRaises(RuntimeUnavailableError):
            self._service.require_runtime(profile.id)

    def test_start_and_stop_use_the_right_units(self) -> None:
        """Starting connects; stopping also stops Docker's socket unit."""
        (profile,) = self._service.discover()
        self._service.start_runtime(profile.id)
        self.assertIsNotNone(self._service.runtime(profile.id))
        self._service.stop_runtime(profile.id)
        self.assertEqual(
            self._units.calls,
            [
                ("start", "docker.service", False),
                ("stop", "docker.socket", False),
                ("stop", "docker.service", False),
            ],
        )
        self.assertIsNone(self._service.runtime(profile.id))

    def test_denied_permission_stops_the_operation(self) -> None:
        """Nothing is connected when Polkit refuses."""
        (profile,) = self._service.discover()
        self._units.error = PermissionRequiredError("no")
        with self.assertRaises(PermissionRequiredError):
            self._service.start_runtime(profile.id)
        self.assertIsNone(self._service.runtime(profile.id))

    def _local_profile(self) -> tuple[Connection, Path]:
        """Add a profile whose socket is a file that exists."""
        socket = self._path.parent / "daemon.sock"
        socket.touch()
        profile = Connection(_DOCKER, _ROOTFUL, f"unix://{socket}")
        self._service.add(profile)
        return profile, socket

    def _replace(self, socket: Path) -> None:
        """Recreate the socket, as a restarting daemon does."""
        fresh = socket.with_suffix(".new")
        fresh.touch()
        fresh.replace(socket)

    def test_disconnect_is_not_undone(self) -> None:
        """Only a new socket, or enabling again, brings the session back."""
        profile, socket = self._local_profile()
        self.assertEqual(self._service.ready_to_autoconnect(), (profile.id,))
        self._service.connect(profile.id)
        self._service.disconnect(profile.id)
        self.assertEqual(self._service.ready_to_autoconnect(), ())
        self._replace(socket)
        self.assertEqual(self._service.ready_to_autoconnect(), (profile.id,))
        self._service.disconnect(profile.id)
        self._service.set_enabled(profile.id, False)
        self._service.set_enabled(profile.id, True)
        self.assertEqual(self._service.ready_to_autoconnect(), (profile.id,))

    def test_startup_skips_a_missing_socket(self) -> None:
        """A runtime that is not running is not reported as a failure."""
        profile, socket = self._local_profile()
        remote = Connection(_DOCKER, _ROOTFUL, "tcp://h:1")
        self._service.add(remote)
        self.assertEqual(self._service.autoconnect_at_startup(), (profile.id, remote.id))
        socket.unlink()
        self.assertEqual(self._service.autoconnect_at_startup(), (remote.id,))

    def test_failure_is_not_retried_while_the_socket_stays(self) -> None:
        """A socket left behind by a stopped daemon is tried once."""
        profile, socket = self._local_profile()
        self._connect_error = RuntimeUnavailableError("refused")
        with self.assertRaises(RuntimeUnavailableError):
            self._service.connect(profile.id)
        self.assertEqual(self._service.ready_to_autoconnect(), ())
        socket.unlink()
        self.assertEqual(self._service.ready_to_autoconnect(), ())
        socket.touch()
        self.assertEqual(self._service.ready_to_autoconnect(), (profile.id,))

    def test_profile_without_unit_cannot_be_controlled(self) -> None:
        """Remote endpoints have no unit to start."""
        profile = Connection(_DOCKER, _ROOTFUL, "tcp://h:1", autostart=True)
        self._service.add(profile)
        self.assertFalse(self._service.can_control(profile))
        with self.assertRaises(ContainerRuntimeError):
            self._service.start_runtime(profile.id)


class SystemdTests(unittest.TestCase):
    """Tests for `SystemdUnitController`."""

    def _controller(self, name: str) -> SystemdUnitController:
        def call(user: bool, method: str, unit: str) -> None:
            del user, method, unit
            raise BusError(name, "failed")

        return SystemdUnitController(call)

    def test_errors_are_classified(self) -> None:
        """Polkit refusals and missing units get their own errors."""
        cases = {
            "org.freedesktop.DBus.Error.AccessDenied": PermissionRequiredError,
            "org.freedesktop.DBus.Error.InteractiveAuthorizationRequired": PermissionRequiredError,
            "org.freedesktop.systemd1.NoSuchUnit": NotFoundError,
            "org.freedesktop.DBus.Error.Failed": ContainerRuntimeError,
        }
        for name, expected in cases.items():
            with self.subTest(name=name), self.assertRaises(expected):
                self._controller(name).start("docker.service", user=False)

    def test_system_grant_is_logged(self) -> None:
        """A successful system-level call records the permission."""
        controller = SystemdUnitController(lambda user, method, unit: None)
        with self.assertLogs("docker_ui.connection.systemd", "INFO") as logs:
            controller.stop("docker.service", user=False)
        self.assertIn("granted", logs.output[0])


if __name__ == "__main__":
    unittest.main()
