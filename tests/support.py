"""Helpers shared by the service tests."""

from __future__ import annotations

from pathlib import Path

from fake_runtime import FakeRuntime

from docker_ui.connection.model import Connection
from docker_ui.connection.service import ConnectionService
from docker_ui.connection.store import ConnectionStore
from docker_ui.runtime.base import ContainerSummary, Endpoint, RuntimeMode


class NoUnits:
    """A unit controller that does nothing."""

    def start(self, unit: str, user: bool) -> None:
        """Ignore."""

    def stop(self, unit: str, user: bool) -> None:
        """Ignore."""


def connected_service(
    directory: str, *runtimes: FakeRuntime
) -> tuple[ConnectionService, list[str]]:
    """Return a service with one connected profile per fake runtime, and their ids."""
    by_url = {f"unix:///run/fake{index}.sock": runtime for index, runtime in enumerate(runtimes)}

    def connector(endpoint: Endpoint) -> FakeRuntime:
        return by_url[endpoint.url]

    service = ConnectionService(
        ConnectionStore(Path(directory) / "connections.json"), NoUnits(), connector, lambda: ()
    )
    ids = []
    for url, runtime in by_url.items():
        kind = runtime.engine
        connection = Connection(kind, RuntimeMode.ROOTFUL, url)
        service.add(connection)
        service.connect(connection.id)
        ids.append(connection.id)
    return service, ids


def container(name: str, image_id: str = "", state: str = "exited") -> ContainerSummary:
    """Return a container row."""
    return ContainerSummary(name, name, "image", state, None, None, image_id)
