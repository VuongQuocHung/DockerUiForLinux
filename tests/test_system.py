"""Prune choices, event filtering and the system service."""

import tempfile
import unittest

from fake_runtime import FakeRuntime
from support import connected_service

from docker_ui.network.service import NetworkService
from docker_ui.runtime.base import Event, InUseError, NetworkSummary, PruneResult
from docker_ui.system.model import PruneGroup, matching, prune_choices
from docker_ui.system.service import SystemService
from docker_ui.volume.service import VolumeService


class ModelTests(unittest.TestCase):
    """Pure rules."""

    def test_volumes_start_unselected(self) -> None:
        """Only volumes, and build cache only when reported."""
        choices = dict(prune_choices(has_build_cache=True))
        self.assertEqual([group for group, on in choices.items() if not on], [PruneGroup.VOLUMES])
        self.assertNotIn(PruneGroup.BUILD_CACHE, dict(prune_choices(has_build_cache=False)))

    def test_event_filter(self) -> None:
        """An empty kind keeps everything."""
        events = [Event(None, "image", "pull", "a"), Event(None, "volume", "create", "b")]
        self.assertEqual(matching(events, ""), events)
        self.assertEqual(matching(events, "volume"), events[1:])


class _Stuck(FakeRuntime):
    def prune_images(self) -> PruneResult:
        raise InUseError("busy")


class SystemServiceTests(unittest.TestCase):
    """Cleanup."""

    def setUp(self) -> None:
        """Connect two fake runtimes."""
        directory = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(directory.cleanup)
        self.runtime = FakeRuntime(networks=[NetworkSummary("n", "n", "bridge")])
        self.stuck = _Stuck()
        connections, (self.cid, self.stuck_id) = connected_service(
            directory.name, self.runtime, self.stuck
        )
        self.service = SystemService(
            connections, NetworkService(connections), VolumeService(connections)
        )

    def test_only_selected_groups_in_order(self) -> None:
        """Containers go first; volumes are left alone unless chosen."""
        result = self.service.prune(
            self.cid, {PruneGroup.IMAGES, PruneGroup.CONTAINERS, PruneGroup.NETWORKS}
        )
        self.assertEqual(result, PruneResult(4, 30))
        self.assertEqual(
            [call[0] for call in self.runtime.calls],
            ["prune_containers", "remove_network", "prune_images"],
        )

    def test_one_failure_does_not_stop_the_rest(self) -> None:
        """The build cache is still pruned when images fail."""
        with self.assertRaisesRegex(Exception, "images: busy"):
            self.service.prune(self.stuck_id, {PruneGroup.IMAGES, PruneGroup.BUILD_CACHE})
        self.assertEqual(self.stuck.calls, [("prune_build_cache",)])


if __name__ == "__main__":
    unittest.main()
