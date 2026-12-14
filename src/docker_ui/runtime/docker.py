"""Adapter from the Docker SDK to `ContainerRuntime`.

Lists use the SDK's low-level API (``client.api``), which costs one request
per list; the high-level collections inspect every object, which is too slow
for polling. See https://docker-py.readthedocs.io/en/stable/api.html.
"""

from __future__ import annotations

import io
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

from docker.client import DockerClient
from docker.errors import APIError, DockerException
from docker.utils import parse_repository_tag

from docker_ui.runtime import image_data, payload
from docker_ui.runtime.base import (
    ContainerRuntime,
    ContainerStats,
    ContainerSummary,
    DiskUsage,
    Event,
    EventStream,
    ImageDetail,
    ImageSummary,
    NetworkSummary,
    RegistryAuth,
    RuntimeInfo,
    RuntimeKind,
    UsageGroup,
    UsageKind,
    VolumeSummary,
    compose_project,
    error_from,
)

_ACTIVE_STATES = ("running", "paused", "restarting")


@contextmanager
def translate_errors() -> Iterator[None]:
    """Re-raise every Docker SDK failure as a `ContainerRuntimeError`."""
    try:
        yield
    except APIError as error:
        raise error_from(error, error.status_code, str(error.explanation or error)) from error
    except (DockerException, OSError) as error:  # requests' errors are OSErrors
        raise error_from(error) from error


class DockerRuntime(ContainerRuntime):
    """A connected Docker daemon."""

    def __init__(self, client: DockerClient, on_close: Callable[[], None] | None = None) -> None:
        """Adapt an already constructed Docker SDK client.

        Args:
            client: the SDK client.
            on_close: releases what the client depends on, such as a tunnel.
        """
        self._client = client
        self._on_close = on_close

    @property
    def kind(self) -> RuntimeKind:
        """Return `RuntimeKind.DOCKER`."""
        return RuntimeKind.DOCKER

    def ping(self) -> None:
        """Check that the daemon answers."""
        with translate_errors():
            self._client.ping()

    def info(self) -> RuntimeInfo:
        """Return the daemon's version and platform.

        Docker does not report the capacity of its data directory, so the
        disk fields stay empty.
        """
        with translate_errors():
            data = self._client.info()
        return RuntimeInfo(
            server_version=payload.text(data, "ServerVersion"),
            operating_system=payload.text(data, "OperatingSystem"),
            architecture=payload.text(data, "Architecture"),
            rootless="name=rootless" in payload.sequence(data, "SecurityOptions"),
        )

    def list_images(self) -> tuple[ImageSummary, ...]:
        """Return the images stored by the daemon."""
        with translate_errors():
            items = self._client.api.images()
        return tuple(
            ImageSummary(
                id=payload.text(item, "Id"),
                tags=tuple(
                    tag
                    for tag in payload.sequence(item, "RepoTags")
                    if isinstance(tag, str) and tag != "<none>:<none>"
                ),
                size=payload.integer(item, "Size"),
                created=payload.timestamp(item.get("Created")),
            )
            for item in items
        )

    def list_containers(self) -> tuple[ContainerSummary, ...]:
        """Return all containers, including stopped ones."""
        with translate_errors():
            items = self._client.api.containers(all=True)
        return tuple(self._container(item) for item in items)

    def list_volumes(self) -> tuple[VolumeSummary, ...]:
        """Return the volumes."""
        with translate_errors():
            data = self._client.api.volumes()
        return tuple(
            VolumeSummary(name=payload.text(item, "Name"), driver=payload.text(item, "Driver"))
            for item in payload.sequence(data, "Volumes")
        )

    def list_networks(self) -> tuple[NetworkSummary, ...]:
        """Return the networks."""
        with translate_errors():
            items = self._client.api.networks()
        return tuple(
            NetworkSummary(
                id=payload.text(item, "Id"),
                name=payload.text(item, "Name"),
                driver=payload.text(item, "Driver"),
            )
            for item in items
        )

    def container_stats(self, container_id: str) -> ContainerStats:
        """Return one usage sample of a container.

        CPU and memory are computed as the Docker CLI does, see
        https://docs.docker.com/reference/cli/docker/container/stats/.
        """
        with translate_errors():
            data = self._client.api.stats(container_id, stream=False)
        cpu, before = payload.mapping(data, "cpu_stats"), payload.mapping(data, "precpu_stats")
        cpu_delta = payload.integer(cpu, "cpu_usage", "total_usage") - payload.integer(
            before, "cpu_usage", "total_usage"
        )
        system_delta = payload.integer(cpu, "system_cpu_usage") - payload.integer(
            before, "system_cpu_usage"
        )
        cpus = payload.integer(cpu, "online_cpus") or 1
        percent = cpu_delta / system_delta * cpus * 100 if system_delta > 0 < cpu_delta else 0.0

        memory = payload.mapping(data, "memory_stats")
        used = payload.integer(memory, "usage")
        cache = payload.integer(memory, "stats", "inactive_file") or payload.integer(
            memory, "stats", "total_inactive_file"
        )
        interfaces = payload.mapping(data, "networks").values()
        block = payload.sequence(data, "blkio_stats", "io_service_bytes_recursive")

        def block_total(operation: str) -> int:
            return sum(
                payload.integer(entry, "value")
                for entry in block
                if payload.text(entry, "op").lower() == operation
            )

        return ContainerStats(
            cpu_percent=percent,
            memory_used=used - cache if cache < used else used,
            memory_limit=payload.integer(memory, "limit"),
            network_received=sum(payload.integer(item, "rx_bytes") for item in interfaces),
            network_sent=sum(payload.integer(item, "tx_bytes") for item in interfaces),
            block_read=block_total("read"),
            block_written=block_total("write"),
        )

    def disk_usage(self) -> DiskUsage:
        """Return storage usage (``system df``).

        API 1.52 added per-category summaries (``ImageUsage`` and so on);
        older daemons only send the object lists. See
        https://docs.docker.com/reference/api/engine/version-history/.
        """
        with translate_errors():
            data = self._client.df()
        groups = []
        for kind, summary_key, fallback in (
            (UsageKind.IMAGES, "ImageUsage", self._image_usage),
            (UsageKind.CONTAINERS, "ContainerUsage", self._container_usage),
            (UsageKind.VOLUMES, "VolumeUsage", self._volume_usage),
            (UsageKind.BUILD_CACHE, "BuildCacheUsage", self._build_cache_usage),
        ):
            if summary_key in data:
                summary = payload.mapping(data, summary_key)
                groups.append(
                    UsageGroup(
                        kind,
                        total=payload.integer(summary, "TotalCount"),
                        active=payload.integer(summary, "ActiveCount"),
                        size=payload.integer(summary, "TotalSize"),
                        reclaimable=payload.integer(summary, "Reclaimable"),
                    )
                )
            else:
                groups.append(fallback(data))
        return DiskUsage(tuple(groups))

    def events(self) -> EventStream:
        """Open the live ``system events`` stream."""
        with translate_errors():
            stream = self._client.events(decode=True)

        def read() -> Iterator[Event]:
            with translate_errors():
                for item in stream:
                    yield self._event(item)

        return EventStream(read(), stream.close)

    def inspect_image(self, reference: str) -> ImageDetail:
        """Return the details of the image named by a tag or ID."""
        with translate_errors():
            data = self._client.api.inspect_image(reference)
            history = self._client.api.history(reference)
        return image_data.image_detail(data, image_data.history_entries(history))

    def pull_image(self, reference: str, auth: RegistryAuth | None = None) -> None:
        """Pull `reference` (with its registry host, tag or digest)."""
        repository, tag = parse_repository_tag(reference)
        credentials = {"username": auth.username, "password": auth.password} if auth else None
        with translate_errors():
            for line in self._client.api.pull(
                repository,
                tag=tag or "latest",
                stream=True,
                decode=True,
                auth_config=credentials,
            ):
                image_data.check_stream(line)

    def tag_image(self, reference: str, repository: str, tag: str) -> None:
        """Add ``repository:tag`` to an image."""
        with translate_errors():
            self._client.api.tag(reference, repository, tag)

    def remove_image(self, reference: str) -> None:
        """Remove one tag, or the image itself when given its ID."""
        with translate_errors():
            self._client.api.remove_image(reference)

    def build_image(self, dockerfile: str, tag: str) -> None:
        """Build an image from a Dockerfile that needs no build context."""
        with translate_errors():
            stream = self._client.api.build(
                fileobj=io.BytesIO(dockerfile.encode()), tag=tag, rm=True, decode=True
            )
            for line in stream:
                image_data.check_stream(line)

    def save_image(self, reference: str, path: Path) -> None:
        """Write the image as a tar archive to `path`."""
        with translate_errors(), path.open("wb") as archive:
            for chunk in self._client.api.get_image(reference):
                archive.write(chunk)

    def load_image(self, path: Path) -> tuple[str, ...]:
        """Load an image archive; return the names or IDs it contained."""
        loaded = []
        with translate_errors(), path.open("rb") as archive:
            for line in self._client.api.load_image(archive):
                image_data.check_stream(line)
                _, found, name = payload.text(line, "stream").partition("Loaded image")
                if found:
                    loaded.append(name.partition(":")[2].strip())
        return tuple(loaded)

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
            name=str(names[0]).lstrip("/") if names else "",
            image=payload.text(item, "Image"),
            state=payload.text(item, "State"),
            compose_project=compose_project(payload.mapping(item, "Labels")),
            created=payload.timestamp(item.get("Created")),
            image_id=payload.text(item, "ImageID"),
        )

    @staticmethod
    def _event(item: Mapping[str, object]) -> Event:
        attributes = payload.mapping(item, "Actor", "Attributes")
        return Event(
            time=payload.timestamp(item.get("time")),
            kind=payload.text(item, "Type"),
            action=payload.text(item, "Action"),
            name=payload.text(attributes, "name") or payload.text(item, "Actor", "ID"),
        )

    @staticmethod
    def _image_usage(data: Mapping[str, object]) -> UsageGroup:
        images = payload.sequence(data, "Images")
        used = [item for item in images if payload.integer(item, "Containers") > 0]
        size = payload.integer(data, "LayersSize")
        used_size = sum(
            payload.integer(item, "Size") - max(payload.integer(item, "SharedSize"), 0)
            for item in used
        )
        return UsageGroup(UsageKind.IMAGES, len(images), len(used), size, max(size - used_size, 0))

    @staticmethod
    def _container_usage(data: Mapping[str, object]) -> UsageGroup:
        containers = payload.sequence(data, "Containers")
        sizes = [
            (payload.text(item, "State") in _ACTIVE_STATES, payload.integer(item, "SizeRw"))
            for item in containers
        ]
        return UsageGroup(
            UsageKind.CONTAINERS,
            total=len(containers),
            active=sum(1 for active, _ in sizes if active),
            size=sum(size for _, size in sizes),
            reclaimable=sum(size for active, size in sizes if not active),
        )

    @staticmethod
    def _volume_usage(data: Mapping[str, object]) -> UsageGroup:
        volumes = payload.sequence(data, "Volumes")
        sizes = [
            (
                payload.integer(item, "UsageData", "RefCount") > 0,
                max(payload.integer(item, "UsageData", "Size"), 0),  # -1 means unknown
            )
            for item in volumes
        ]
        return UsageGroup(
            UsageKind.VOLUMES,
            total=len(volumes),
            active=sum(1 for active, _ in sizes if active),
            size=sum(size for _, size in sizes),
            reclaimable=sum(size for active, size in sizes if not active),
        )

    @staticmethod
    def _build_cache_usage(data: Mapping[str, object]) -> UsageGroup:
        records = payload.sequence(data, "BuildCache")
        owned = [item for item in records if not payload.boolean(item, "Shared")]
        return UsageGroup(
            UsageKind.BUILD_CACHE,
            total=len(records),
            active=sum(1 for item in records if payload.boolean(item, "InUse")),
            size=sum(payload.integer(item, "Size") for item in owned),
            reclaimable=sum(
                payload.integer(item, "Size")
                for item in owned
                if not payload.boolean(item, "InUse")
            ),
        )
