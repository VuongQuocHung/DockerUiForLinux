"""Tests for `docker_ui.runtime.docker` against a mocked SDK client."""

from __future__ import annotations

import unittest
from unittest import mock

from docker.errors import APIError, DockerException

from docker_ui.runtime.base import (
    ContainerStats,
    NotFoundError,
    RuntimeUnavailableError,
    UsageGroup,
    UsageKind,
)
from docker_ui.runtime.docker import DockerRuntime


class DockerRuntimeTests(unittest.TestCase):
    """Parsing and error mapping of `DockerRuntime`."""

    def setUp(self) -> None:
        """Wrap a mocked Docker client."""
        self._client = mock.MagicMock()
        self._runtime = DockerRuntime(self._client)

    def test_info_detects_rootless(self) -> None:
        """The rootless security option sets the flag."""
        self._client.info.return_value = {
            "ServerVersion": "29.0",
            "OperatingSystem": "Ubuntu",
            "Architecture": "x86_64",
            "SecurityOptions": ["name=seccomp", "name=rootless"],
        }
        info = self._runtime.info()
        self.assertTrue(info.rootless)
        self.assertEqual(info.server_version, "29.0")
        self.assertIsNone(info.disk_total)

    def test_lists(self) -> None:
        """Each list maps the daemon's JSON onto summaries."""
        api = self._client.api
        api.images.return_value = [{"Id": "sha256:1", "RepoTags": ["<none>:<none>"], "Size": 5}]
        api.containers.return_value = [
            {
                "Id": "c1",
                "Names": ["/web"],
                "Image": "nginx",
                "State": "running",
                "Created": 0,
                "Labels": {"com.docker.compose.project": "site"},
            }
        ]
        api.volumes.return_value = {"Volumes": None}
        api.networks.return_value = [{"Id": "n1", "Name": "bridge", "Driver": "bridge"}]

        self.assertEqual(self._runtime.list_images()[0].tags, ())
        container = self._runtime.list_containers()[0]
        self.assertEqual((container.name, container.compose_project), ("web", "site"))
        self.assertEqual(self._runtime.list_volumes(), ())
        self.assertEqual(self._runtime.list_networks()[0].name, "bridge")

    def test_container_stats(self) -> None:
        """CPU, memory, network and block figures follow the Docker CLI."""
        self._client.api.stats.return_value = {
            "cpu_stats": {
                "cpu_usage": {"total_usage": 300},
                "system_cpu_usage": 2000,
                "online_cpus": 4,
            },
            "precpu_stats": {"cpu_usage": {"total_usage": 100}, "system_cpu_usage": 1000},
            "memory_stats": {"usage": 100, "limit": 1000, "stats": {"inactive_file": 40}},
            "networks": {"eth0": {"rx_bytes": 1, "tx_bytes": 2}, "eth1": {"rx_bytes": 3}},
            "blkio_stats": {
                "io_service_bytes_recursive": [
                    {"op": "read", "value": 7},
                    {"op": "Write", "value": 9},
                ]
            },
        }
        self.assertEqual(
            self._runtime.container_stats("c1"),
            ContainerStats(80.0, 60, 1000, 4, 2, 7, 9),
        )

    def test_disk_usage_prefers_summaries(self) -> None:
        """API 1.52 summaries are used as they are."""
        summary = {"TotalCount": 2, "ActiveCount": 1, "TotalSize": 10, "Reclaimable": 4}
        self._client.df.return_value = {
            key: summary
            for key in ("ImageUsage", "ContainerUsage", "VolumeUsage", "BuildCacheUsage")
        }
        usage = self._runtime.disk_usage()
        self.assertEqual(usage.groups[0], UsageGroup(UsageKind.IMAGES, 2, 1, 10, 4))
        self.assertEqual(len(usage.groups), 4)

    def test_disk_usage_from_object_lists(self) -> None:
        """Older daemons only send lists, which are summed like the CLI does."""
        self._client.df.return_value = {
            "LayersSize": 100,
            "Images": [
                {"Containers": 1, "Size": 60, "SharedSize": 10},
                {"Containers": 0, "Size": 50, "SharedSize": -1},
            ],
            "Containers": [{"State": "running", "SizeRw": 3}, {"State": "exited", "SizeRw": 4}],
            "Volumes": [{"UsageData": {"RefCount": 0, "Size": 8}}],
            "BuildCache": [{"Size": 6, "InUse": False}, {"Size": 9, "Shared": True}],
        }
        self.assertEqual(
            self._runtime.disk_usage().groups,
            (
                UsageGroup(UsageKind.IMAGES, 2, 1, 100, 50),
                UsageGroup(UsageKind.CONTAINERS, 2, 1, 7, 4),
                UsageGroup(UsageKind.VOLUMES, 1, 0, 8, 8),
                UsageGroup(UsageKind.BUILD_CACHE, 2, 0, 6, 6),
            ),
        )

    def test_events(self) -> None:
        """Events are converted, and closing stops the SDK stream."""
        stream = mock.MagicMock()
        stream.__iter__.return_value = iter(
            [
                {
                    "Type": "container",
                    "Action": "start",
                    "time": 0,
                    "Actor": {"ID": "c1", "Attributes": {"name": "web"}},
                }
            ]
        )
        self._client.events.return_value = stream
        events = self._runtime.events()
        (event,) = list(events)
        self.assertEqual((event.kind, event.action, event.name), ("container", "start", "web"))
        events.close()
        stream.close.assert_called_once()

    def test_errors_are_translated(self) -> None:
        """SDK and transport errors become runtime errors."""
        response = mock.MagicMock(status_code=404)
        self._client.api.images.side_effect = APIError("nope", response=response)
        with self.assertRaises(NotFoundError):
            self._runtime.list_images()
        for error in (DockerException("down"), ConnectionError("refused")):
            self._client.ping.side_effect = error
            with self.subTest(error=error), self.assertRaises(RuntimeUnavailableError):
                self._runtime.ping()


if __name__ == "__main__":
    unittest.main()
