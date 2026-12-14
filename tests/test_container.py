"""Compose grouping, the create form's texts, IO rates and the container service."""

import logging
import tempfile
import unittest

from fake_runtime import FakeRuntime
from support import connected_service

from docker_ui.container.model import (
    RateTracker,
    format_mount,
    format_port,
    group_by_project,
    parse_env,
    parse_mount,
    parse_port,
)
from docker_ui.container.service import ContainerService
from docker_ui.pairs import parse_pairs
from docker_ui.runtime.base import (
    ContainerRuntimeError,
    ContainerSpec,
    ContainerStats,
    ContainerSummary,
    MountSpec,
    PortMapping,
)
from docker_ui.runtime.container_data import container_detail

_INSPECT = {
    "Id": "abc",
    "Name": "/web",
    "Image": "sha256:1",
    "Created": "2026-01-02T03:04:05.123456789Z",
    "Config": {
        "Image": "nginx:latest",
        "Env": ["A=1"],
        "Cmd": ["nginx"],
        "Labels": {"com.docker.compose.project": "shop"},
    },
    "State": {"Status": "running", "Health": {"Status": "healthy"}},
    "HostConfig": {
        "PortBindings": {"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8080"}]},
        "NetworkMode": "shop_default",
        "RestartPolicy": {"Name": "no"},
        "NanoCpus": 1_500_000_000,
        "Memory": 1048576,
    },
    "Mounts": [
        {"Type": "volume", "Name": "data", "Destination": "/data", "RW": True},
        {"Type": "volume", "Name": "f" * 64, "Destination": "/anonymous", "RW": True},
        {"Type": "bind", "Source": "/etc/x", "Destination": "/x", "RW": False},
    ],
    "NetworkSettings": {"Networks": {"shop_default": {"IPAddress": "10.0.0.2"}}},
}


def _summary(name: str, project: str | None, state: str = "running") -> ContainerSummary:
    return ContainerSummary(name, name, "image", state, project, None)


class ModelTests(unittest.TestCase):
    """Pure functions."""

    def test_group_by_project(self) -> None:
        """Projects are grouped and sorted; the rest stay single."""
        groups, single = group_by_project(
            [_summary("b1", "b"), _summary("x", None), _summary("a1", "a", "exited")]
        )
        self.assertEqual([(g.project, g.running) for g in groups], [("a", 0), ("b", 1)])
        self.assertEqual([item.name for item in single], ["x"])

    def test_ports(self) -> None:
        """Each written form reads back."""
        for text, port in (
            ("80", PortMapping(80)),
            ("8080:80/udp", PortMapping(80, "udp", 8080)),
            ("127.0.0.1:8080:80", PortMapping(80, "tcp", 8080, "127.0.0.1")),
            ("127.0.0.1::80", PortMapping(80, "tcp", None, "127.0.0.1")),
            ("[::1]:8080:80", PortMapping(80, "tcp", 8080, "::1")),
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_port(text), port)
                self.assertEqual(parse_port(format_port(port)), port)
        for text in ("", "0", "70000", "a:80", "80/icmp", "1:2:3:4"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_port(text)

    def test_mounts(self) -> None:
        """Volumes and host paths, optionally read-only."""
        self.assertEqual(parse_mount("data:/var/lib"), MountSpec("data", "/var/lib"))
        self.assertEqual(format_mount(parse_mount("/a:/b:ro")), "/a:/b:ro")
        for text in ("data", "data:relative", ":/x", "a:/b:rx"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_mount(text)

    def test_env_and_labels(self) -> None:
        """Errors never repeat a value."""
        self.assertEqual(parse_env(["A=b c"]), ("A=b c",))
        with self.assertRaises(ValueError) as caught:
            parse_env(["bad name=hunter2"])
        self.assertNotIn("hunter2", str(caught.exception))
        self.assertEqual(parse_pairs('a=1 b="two words"'), (("a", "1"), ("b", "two words")))
        with self.assertRaises(ValueError):
            parse_pairs("novalue")

    def test_rates(self) -> None:
        """Rates need two samples and never go negative."""
        tracker = RateTracker()
        first = tracker.update(ContainerStats(None, 1, 2, 100, 100, 0, 0), 10.0)
        self.assertIsNone(first.network_received)
        second = tracker.update(ContainerStats(5.0, 1, 2, 300, 50, 10, 0), 12.0)
        self.assertEqual(
            (second.network_received, second.network_sent, second.block_read), (100.0, 0.0, 5.0)
        )


class InspectTests(unittest.TestCase):
    """The shared ``inspect`` parser."""

    def test_detail_and_clone_settings(self) -> None:
        """Anonymous volumes are left out of the settings."""
        detail = container_detail(_INSPECT)
        self.assertEqual(
            (detail.name, detail.state, detail.health, detail.compose_project),
            ("web", "running", "healthy", "shop"),
        )
        spec = detail.spec
        self.assertEqual(spec.ports, (PortMapping(80, "tcp", 8080),))
        self.assertEqual(spec.mounts, (MountSpec("data", "/data"), MountSpec("/etc/x", "/x", True)))
        self.assertEqual((spec.network, spec.cpus, spec.restart_policy), ("shop_default", 1.5, ""))
        self.assertNotIn("A=1", repr(spec))

    def test_clone_keeps_the_network(self) -> None:
        """Podman's modes are mapped back to the network to join."""
        for mode, attached, wanted in (
            ("bridge", "bridge", ""),
            ("bridge", "podman", ""),
            ("pasta", "pasta", ""),
            ("slirp4netns", "slirp4netns", ""),
            ("bridge", "backend", "backend"),
            ("backend", "backend", "backend"),
            ("host", "host", "host"),
            ("container:abc", "", ""),
        ):
            data = {
                "HostConfig": {"NetworkMode": mode},
                "NetworkSettings": {"Networks": {attached: {}} if attached else {}},
            }
            with self.subTest(mode=mode, attached=attached):
                self.assertEqual(container_detail(data).spec.network, wanted)

    def test_clone_drops_the_generated_hostname(self) -> None:
        """The old container's ID is not copied; a chosen host name is."""
        for hostname, wanted in (("abc123", ("A=1",)), ("web", ("A=1", "HOSTNAME=web"))):
            data = {
                "Id": "abc123def",
                "Config": {"Hostname": hostname, "Env": ["A=1", f"HOSTNAME={hostname}"]},
            }
            with self.subTest(hostname=hostname):
                self.assertEqual(container_detail(data).spec.env, wanted)


class _FailingCreate(FakeRuntime):
    def create_container(self, spec: ContainerSpec) -> str:
        raise ContainerRuntimeError(f"bad variable {spec.env[0]}")


class ContainerServiceTests(unittest.TestCase):
    """Create, stop and delete."""

    def setUp(self) -> None:
        """Connect one fake runtime."""
        directory = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(directory.cleanup)
        self.runtime = FakeRuntime()
        self.failing = _FailingCreate()
        connections, (self.cid, self.failing_id) = connected_service(
            directory.name, self.runtime, self.failing
        )
        self.service = ContainerService(connections)

    def test_create_and_start_without_logging_values(self) -> None:
        """Environment values never reach the log."""
        spec = ContainerSpec("nginx", "web", env=("TOKEN=hunter2",))
        with self.assertLogs("docker_ui", logging.INFO) as logs:
            self.service.create(self.cid, spec)
        self.assertEqual(self.runtime.calls, [("create", spec), ("start", "new-id")])
        self.assertNotIn("hunter2", "".join(logs.output))

    def test_create_error_is_redacted(self) -> None:
        """A daemon echoing a value is censored."""
        with self.assertRaises(ContainerRuntimeError) as caught:
            self.service.create(self.failing_id, ContainerSpec("nginx", env=("T=hunter2",)))
        self.assertNotIn("hunter2", str(caught.exception))

    def test_stop_and_delete_try_every_container(self) -> None:
        """One failure does not stop the others."""
        self.runtime.failing = {"a"}
        with self.assertRaisesRegex(ContainerRuntimeError, "cannot remove a"):
            self.service.delete(self.cid, [("a", "first"), ("b", "second")])
        self.assertEqual(self.runtime.calls, [("remove", "a"), ("remove", "b")])
        self.service.stop(self.cid, [("c", "third")])
        self.assertEqual(self.runtime.calls[-1], ("stop", "c"))


if __name__ == "__main__":
    unittest.main()
