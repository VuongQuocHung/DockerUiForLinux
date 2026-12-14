"""Adapter from the Podman SDK to `ContainerRuntime`.

The daemon speaks the libpod API, whose JSON differs from Docker's:
https://docs.podman.io/en/latest/_static/api.html. Where podman-py offers no
suitable method (stats samples, a cancellable event stream), the request goes
through the SDK's own HTTP client, ``client.api``.
"""

from __future__ import annotations

import json
import socket
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress

from podman import PodmanClient
from podman.errors import APIError, DockerException, PodmanError

from docker_ui.runtime import payload
from docker_ui.runtime.base import (
    ContainerRuntime,
    ContainerRuntimeError,
    ContainerStats,
    ContainerSummary,
    DiskUsage,
    Event,
    EventStream,
    ImageSummary,
    NetworkSummary,
    NotFoundError,
    RuntimeInfo,
    RuntimeKind,
    UsageGroup,
    UsageKind,
    VolumeSummary,
    compose_project,
    error_from,
)


@contextmanager
def translate_errors() -> Iterator[None]:
    """Re-raise every Podman SDK failure as a `ContainerRuntimeError`."""
    try:
        yield
    except APIError as error:
        raise error_from(error, error.status_code, str(error.explanation or error)) from error
    except (PodmanError, DockerException, OSError) as error:
        raise error_from(error) from error


class PodmanRuntime(ContainerRuntime):
    """A connected Podman service."""

    def __init__(
        self,
        client: PodmanClient,
        on_close: Callable[[], None] | None = None,
        clock: Callable[[], int] = time.monotonic_ns,
    ) -> None:
        """Adapt an already constructed Podman SDK client.

        Args:
            client: the SDK client.
            on_close: releases what the client depends on, such as a tunnel.
            clock: nanosecond clock used to turn CPU time into a percentage.
        """
        self._client = client
        self._on_close = on_close
        self._clock = clock
        # Container ID -> (clock reading, CPU nanoseconds) of the last sample.
        self._cpu_samples: dict[str, tuple[int, int]] = {}

    @property
    def kind(self) -> RuntimeKind:
        """Return `RuntimeKind.PODMAN`."""
        return RuntimeKind.PODMAN

    def ping(self) -> None:
        """Check that the service answers."""
        with translate_errors():
            self._client.ping()

    def info(self) -> RuntimeInfo:
        """Return the service's version, platform and storage capacity."""
        with translate_errors():
            data = self._client.info()
        distribution = " ".join(
            part
            for part in (
                payload.text(data, "host", "distribution", "distribution"),
                payload.text(data, "host", "distribution", "version"),
            )
            if part
        )
        return RuntimeInfo(
            server_version=payload.text(data, "version", "Version"),
            operating_system=distribution or payload.text(data, "host", "os"),
            architecture=payload.text(data, "host", "arch"),
            rootless=payload.boolean(data, "host", "security", "rootless"),
            disk_total=payload.optional_integer(data, "store", "graphRootAllocated"),
            disk_used=payload.optional_integer(data, "store", "graphRootUsed"),
        )

    def list_images(self) -> tuple[ImageSummary, ...]:
        """Return the images stored by the service."""
        with translate_errors():
            items = [image.attrs for image in self._client.images.list()]
        return tuple(
            ImageSummary(
                id=payload.text(item, "Id"),
                tags=tuple(
                    tag
                    for tag in payload.sequence(item, "RepoTags")
                    # Digest references and the untagged placeholder are not tags.
                    if isinstance(tag, str) and "@" not in tag and tag != "<none>:<none>"
                ),
                size=payload.integer(item, "Size"),
                created=payload.timestamp(item.get("Created")),
            )
            for item in items
        )

    def list_containers(self) -> tuple[ContainerSummary, ...]:
        """Return all containers, including stopped ones."""
        with translate_errors():
            items = [container.attrs for container in self._client.containers.list(all=True)]
        return tuple(self._container(item) for item in items)

    def list_volumes(self) -> tuple[VolumeSummary, ...]:
        """Return the volumes."""
        with translate_errors():
            items = [volume.attrs for volume in self._client.volumes.list()]
        return tuple(
            VolumeSummary(name=payload.text(item, "Name"), driver=payload.text(item, "Driver"))
            for item in items
        )

    def list_networks(self) -> tuple[NetworkSummary, ...]:
        """Return the networks."""
        with translate_errors():
            items = [network.attrs for network in self._client.networks.list()]
        return tuple(
            NetworkSummary(
                id=payload.text(item, "id"),
                name=payload.text(item, "name"),
                driver=payload.text(item, "driver"),
            )
            for item in items
        )

    def container_stats(self, container_id: str) -> ContainerStats:
        """Return one usage sample of a running container.

        A one-shot libpod sample only carries the CPU average since the
        container started, so the current load is derived from the CPU time
        used since the previous call; the first call reports no CPU value.
        """
        with translate_errors():
            response = self._client.api.get(
                "/containers/stats", params={"containers": container_id, "stream": False}
            )
            response.raise_for_status()
            data = response.json()
        samples = payload.sequence(data, "Stats")
        if not samples:
            raise NotFoundError(f"No statistics for container {container_id}")
        sample = samples[0]

        now, cpu_time = self._clock(), payload.integer(sample, "CPUNano")
        previous = self._cpu_samples.get(container_id)
        self._cpu_samples[container_id] = (now, cpu_time)
        percent = None
        if previous is not None and now > previous[0]:
            percent = max(cpu_time - previous[1], 0) / (now - previous[0]) * 100

        interfaces = payload.mapping(sample, "Network").values()
        return ContainerStats(
            cpu_percent=percent,
            memory_used=payload.integer(sample, "MemUsage"),
            memory_limit=payload.integer(sample, "MemLimit"),
            # Podman 4 sends totals; Podman 5 sends one entry per interface.
            network_received=sum(payload.integer(item, "RxBytes") for item in interfaces)
            or payload.integer(sample, "NetInput"),
            network_sent=sum(payload.integer(item, "TxBytes") for item in interfaces)
            or payload.integer(sample, "NetOutput"),
            block_read=payload.integer(sample, "BlockInput"),
            block_written=payload.integer(sample, "BlockOutput"),
        )

    def disk_usage(self) -> DiskUsage:
        """Return storage usage, computed as ``podman system df`` does.

        See https://github.com/containers/podman/blob/v5.8/cmd/podman/system/df.go.
        """
        with translate_errors():
            data = self._client.df()

        images = payload.sequence(data, "Images")
        used_images = {
            payload.text(item, "ImageID"): payload.integer(item, "UniqueSize")
            for item in images
            if payload.integer(item, "Containers") > 0
        }
        image_size = payload.integer(data, "ImagesSize")

        containers = [
            (payload.text(item, "Status") == "running", payload.integer(item, "RWSize"))
            for item in payload.sequence(data, "Containers")
        ]
        volumes = payload.sequence(data, "Volumes")

        return DiskUsage(
            (
                UsageGroup(
                    UsageKind.IMAGES,
                    total=len(images),
                    active=len(used_images),
                    size=image_size,
                    reclaimable=max(image_size - sum(used_images.values()), 0),
                ),
                UsageGroup(
                    UsageKind.CONTAINERS,
                    total=len(containers),
                    active=sum(1 for running, _ in containers if running),
                    size=sum(size for _, size in containers),
                    reclaimable=sum(size for running, size in containers if not running),
                ),
                UsageGroup(
                    UsageKind.VOLUMES,
                    total=len(volumes),
                    active=sum(1 for item in volumes if payload.integer(item, "Links") > 0),
                    size=sum(payload.integer(item, "Size") for item in volumes),
                    reclaimable=sum(payload.integer(item, "ReclaimableSize") for item in volumes),
                ),
            )
        )

    def events(self) -> EventStream:
        """Open the live ``system events`` stream.

        podman-py's own ``events()`` cannot be cancelled while it waits, so
        the response is read here and `EventStream.close` shuts its socket
        down, as docker-py does for its streams.
        """
        with translate_errors():
            response = self._client.api.get("/events", params={"stream": True}, stream=True)
            response.raise_for_status()
        # No public API reaches the socket; docker-py takes the same path.
        connection: socket.socket = response.raw._fp.fp.raw._sock  # pylint: disable=protected-access
        closed = False

        def read() -> Iterator[Event]:
            try:
                with translate_errors():
                    for line in response.iter_lines(chunk_size=None):
                        if line:
                            yield self._event(json.loads(line))
            except (ContainerRuntimeError, ValueError, AttributeError):
                # Shutting the socket down makes the pending read fail.
                if not closed:
                    raise
            finally:
                response.close()

        def close() -> None:
            nonlocal closed
            closed = True
            with suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)

        return EventStream(read(), close)

    def close(self) -> None:
        """Release the connection."""
        self._client.close()
        if self._on_close is not None:
            self._on_close()

    @staticmethod
    def _container(item: Mapping[str, object]) -> ContainerSummary:
        names = payload.sequence(item, "Names")
        return ContainerSummary(
            id=payload.text(item, "Id"),
            name=str(names[0]) if names else "",
            image=payload.text(item, "Image"),
            state=payload.text(item, "State"),
            compose_project=compose_project(payload.mapping(item, "Labels")),
            created=payload.timestamp(item.get("Created")),
        )

    @staticmethod
    def _event(item: object) -> Event:
        return Event(
            time=payload.timestamp(payload.optional_integer(item, "time")),
            kind=payload.text(item, "Type"),
            action=payload.text(item, "Action"),
            name=payload.text(item, "Actor", "Attributes", "name")
            or payload.text(item, "Actor", "ID"),
        )
