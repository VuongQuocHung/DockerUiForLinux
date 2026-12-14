"""Tests for `docker_ui.runtime.podman` and the factory.

The real podman-py client talks to a small fake libpod service on a Unix
socket, so URL building, error mapping and stream cancellation are exercised
without Podman installed. Response shapes follow Podman 5.8's Go types.
"""

from __future__ import annotations

import json
import os
import socketserver
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit

from docker_ui.runtime.base import (
    ContainerRuntime,
    Endpoint,
    Event,
    NotFoundError,
    PermissionRequiredError,
    RuntimeKind,
    RuntimeUnavailableError,
    TlsConfig,
    UnsupportedError,
    UsageGroup,
    UsageKind,
)
from docker_ui.runtime.factory import connect
from docker_ui.runtime.podman import PodmanRuntime

_RESPONSES: dict[str, object] = {
    "info": {
        "host": {
            "arch": "amd64",
            "os": "linux",
            "distribution": {"distribution": "fedora", "version": "43"},
            "security": {"rootless": True},
        },
        "store": {"graphRootAllocated": 1000, "graphRootUsed": 400},
        "version": {"Version": "5.8.0"},
    },
    "images/json": [{"Id": "abc", "RepoTags": ["a:1", "a@sha256:ff"], "Size": 5, "Created": 0}],
    "containers/json": [
        {
            "Id": "c1",
            "Names": ["web"],
            "Image": "nginx",
            "State": "running",
            "Created": "2026-01-02T03:04:05.123456789Z",
            "Labels": None,
        }
    ],
    "volumes/json": [{"Name": "data", "Driver": "local"}],
    "networks/json": [{"name": "podman", "id": "n1", "driver": "bridge"}],
    "system/df": {
        "ImagesSize": 100,
        "Images": [
            {"ImageID": "a", "Containers": 1, "UniqueSize": 30},
            {"ImageID": "a", "Containers": 1, "UniqueSize": 30},
            {"ImageID": "b", "Containers": 0, "UniqueSize": 70},
        ],
        "Containers": [{"Status": "running", "RWSize": 3}, {"Status": "exited", "RWSize": 4}],
        "Volumes": [{"Links": 0, "Size": 8, "ReclaimableSize": 8}],
    },
    "containers/stats": {
        "Error": None,
        "Stats": [
            {
                "CPUNano": 500,
                "MemUsage": 10,
                "MemLimit": 100,
                "Network": {"eth0": {"RxBytes": 1, "TxBytes": 2}},
                "BlockInput": 3,
                "BlockOutput": 4,
            }
        ],
    },
}

_EVENT = {
    "Type": "container",
    "Action": "start",
    "time": 0,
    "Actor": {"ID": "c1", "Attributes": {"name": "web"}},
}


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def address_string(self) -> str:
        """Return a fixed peer name: Unix sockets have no address."""
        return "test"

    def log_message(self, format: str, *args: object) -> None:  # pylint: disable=redefined-builtin
        """Keep the test output clean."""

    def do_GET(self) -> None:  # pylint: disable=invalid-name
        """Serve the canned libpod responses."""
        path = urlsplit(self.path).path.split("/libpod/", 1)[-1]
        if path == "events":
            self._stream_one_event()
        elif path == "_ping":
            self._reply(200, "OK")
        elif path in _RESPONSES:
            self._reply(200, _RESPONSES[path])
        else:
            self._reply(404, {"cause": "no such object", "message": "no such object"})

    def _reply(self, status: int, body: object) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _stream_one_event(self) -> None:
        line = json.dumps(_EVENT).encode() + b"\n"
        self.send_response(200)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        self.wfile.write(f"{len(line):x}\r\n".encode() + line + b"\r\n")
        self.wfile.flush()
        self.rfile.read(1)  # stay open until the client goes away
        self.close_connection = True


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    block_on_close = False


class PodmanRuntimeTests(unittest.TestCase):
    """`PodmanRuntime` against the fake service."""

    def setUp(self) -> None:
        """Start the fake service and connect to it."""
        tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(tmp.cleanup)
        self._socket = Path(tmp.name) / "podman.sock"
        server = _Server(str(self._socket), _Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self._runtime: ContainerRuntime = connect(
            Endpoint(RuntimeKind.PODMAN, f"unix://{self._socket}")
        )
        self.addCleanup(self._runtime.close)

    def test_info(self) -> None:
        """Nested libpod info is flattened."""
        info = self._runtime.info()
        self.assertEqual(
            (info.server_version, info.operating_system, info.rootless),
            ("5.8.0", "fedora 43", True),
        )
        self.assertEqual((info.disk_total, info.disk_used), (1000, 400))

    def test_lists(self) -> None:
        """Each list maps libpod JSON onto summaries."""
        self.assertEqual(self._runtime.list_images()[0].tags, ("a:1",))
        container = self._runtime.list_containers()[0]
        self.assertEqual((container.name, container.state), ("web", "running"))
        self.assertIsNotNone(container.created)
        self.assertEqual(self._runtime.list_volumes()[0].name, "data")
        self.assertEqual(self._runtime.list_networks()[0].name, "podman")

    def test_disk_usage(self) -> None:
        """Totals follow the `podman system df` rules."""
        self.assertEqual(
            self._runtime.disk_usage().groups,
            (
                UsageGroup(UsageKind.IMAGES, 3, 1, 100, 70),
                UsageGroup(UsageKind.CONTAINERS, 2, 1, 7, 4),
                UsageGroup(UsageKind.VOLUMES, 1, 0, 8, 8),
            ),
        )

    def test_cpu_percent_needs_two_samples(self) -> None:
        """The first sample has no CPU value; later ones use the delta."""
        ticks = iter([0, 1000])
        assert isinstance(self._runtime, PodmanRuntime)
        client = self._runtime._client  # pylint: disable=protected-access
        runtime = PodmanRuntime(client, clock=lambda: next(ticks))
        first = runtime.container_stats("c1")
        self.assertIsNone(first.cpu_percent)
        self.assertEqual((first.network_received, first.network_sent), (1, 2))
        self.assertEqual(runtime.container_stats("c1").cpu_percent, 0.0)

    def test_missing_resource(self) -> None:
        """A 404 from the service becomes `NotFoundError`."""
        saved = _RESPONSES.pop("containers/stats")
        self.addCleanup(_RESPONSES.__setitem__, "containers/stats", saved)
        with self.assertRaises(NotFoundError):
            self._runtime.container_stats("gone")

    def test_events_can_be_stopped_while_waiting(self) -> None:
        """Closing from another thread ends a blocked reader."""
        stream = self._runtime.events()
        received: list[Event] = []
        reader = threading.Thread(target=lambda: received.extend(stream), daemon=True)
        reader.start()
        deadline = time.monotonic() + 5
        while not received and time.monotonic() < deadline:
            time.sleep(0.01)
        stream.close()
        reader.join(timeout=5)
        self.assertFalse(reader.is_alive())
        self.assertEqual([(event.action, event.name) for event in received], [("start", "web")])

    @unittest.skipIf(os.geteuid() == 0, "root ignores socket permissions")
    def test_socket_without_permission(self) -> None:
        """EACCES on the socket is reported as a permission problem."""
        self._socket.chmod(0)
        with self.assertRaises(PermissionRequiredError):
            connect(Endpoint(RuntimeKind.PODMAN, f"unix://{self._socket}"))


class FactoryTests(unittest.TestCase):
    """Failures of `connect`."""

    def test_unreachable_daemon(self) -> None:
        """A missing socket is reported for both engines."""
        for kind in RuntimeKind:
            with self.subTest(kind=kind), self.assertRaises(RuntimeUnavailableError):
                connect(Endpoint(kind, "unix:///nonexistent/api.sock"))

    def test_podman_tls_is_refused(self) -> None:
        """TLS must never be silently dropped."""
        with self.assertRaises(UnsupportedError):
            connect(Endpoint(RuntimeKind.PODMAN, "tcp://host:1", tls=TlsConfig()))


if __name__ == "__main__":
    unittest.main()
