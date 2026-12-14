"""The network rules."""

import tempfile
import unittest

from fake_runtime import FakeRuntime
from support import connected_service, container

from docker_ui.network.model import allowed_drivers, check_spec, is_built_in
from docker_ui.network.service import NetworkService
from docker_ui.runtime.base import (
    InUseError,
    NetworkSpec,
    NetworkSummary,
    RuntimeKind,
    RuntimeMode,
    UnsupportedError,
)


class ModelTests(unittest.TestCase):
    """Pure rules."""

    def test_built_in_networks(self) -> None:
        """Each engine owns its own set."""
        self.assertTrue(is_built_in(RuntimeKind.DOCKER, "host"))
        self.assertFalse(is_built_in(RuntimeKind.DOCKER, "podman"))
        self.assertTrue(is_built_in(RuntimeKind.PODMAN, "podman"))

    def test_rootless_podman_has_no_parented_drivers(self) -> None:
        """macvlan and ipvlan need the host's interfaces."""
        drivers = ("bridge", "macvlan", "ipvlan")
        self.assertEqual(
            allowed_drivers(drivers, RuntimeKind.PODMAN, RuntimeMode.ROOTLESS), ("bridge",)
        )
        self.assertEqual(
            allowed_drivers(drivers, RuntimeKind.DOCKER, RuntimeMode.ROOTLESS), drivers
        )

    def test_spec(self) -> None:
        """Addresses must agree with the subnet."""
        check_spec(
            NetworkSpec("n", subnet="10.0.0.0/24", gateway="10.0.0.1", ip_range="10.0.0.128/25")
        )
        for spec in (
            NetworkSpec(""),
            NetworkSpec("n", gateway="10.0.0.1"),
            NetworkSpec("n", subnet="10.0.0.1/24"),
            NetworkSpec("n", subnet="10.0.0.0/24", gateway="10.0.1.1"),
            NetworkSpec("n", subnet="10.0.0.0/24", ip_range="10.0.1.0/25"),
            NetworkSpec("n", subnet="10.0.0.0/24", ip_range="fd00::/64"),
            NetworkSpec("n", mtu=10),
            NetworkSpec("n", parent="eth0"),
            NetworkSpec("n", driver="macvlan", mode="l2"),
            NetworkSpec("n", attachable=True),
        ):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                check_spec(spec)


class NetworkServiceTests(unittest.TestCase):
    """Delete, prune and DNS."""

    def setUp(self) -> None:
        """Connect one fake runtime."""
        directory = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(directory.cleanup)
        self.runtime = FakeRuntime(
            networks=[NetworkSummary(n, n, "bridge") for n in ("bridge", "used", "free")],
            attached={"used": (container("db"),)},
        )
        connections, (self.cid,) = connected_service(directory.name, self.runtime)
        self.service = NetworkService(connections)

    def test_delete_is_blocked(self) -> None:
        """Built-in networks and ones with stopped containers stay."""
        with self.assertRaisesRegex(InUseError, "used is used by db"):
            self.service.delete(self.cid, ["free", "used"])
        with self.assertRaisesRegex(InUseError, "built-in"):
            self.service.delete(self.cid, ["bridge"])
        self.assertEqual(self.runtime.calls, [])

    def test_prune_keeps_built_in_and_used(self) -> None:
        """Only the free user network goes."""
        self.assertEqual(self.service.prune(self.cid).removed, 1)
        self.assertEqual(self.runtime.calls, [("remove_network", "free")])

    def test_dns(self) -> None:
        """Only the difference is sent, and only where supported."""
        with self.assertRaises(UnsupportedError):
            self.service.update_dns(self.cid, "free", ["1.1.1.1"])
        self.runtime.dns_update = True
        self.runtime.dns_servers = ("8.8.8.8", "9.9.9.9")
        self.service.update_dns(self.cid, "free", ["9.9.9.9", "1.1.1.1"])
        self.assertEqual(self.runtime.calls, [("dns", "free", ("1.1.1.1",), ("8.8.8.8",))])


if __name__ == "__main__":
    unittest.main()
