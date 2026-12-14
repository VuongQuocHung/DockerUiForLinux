"""An in-memory `ContainerRuntime` for service tests."""

from __future__ import annotations

from dataclasses import dataclass, field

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
    VolumeSummary,
)


@dataclass
class FakeRuntime(ContainerRuntime):  # pylint: disable=too-many-instance-attributes
    """Serves the data it was given; raises `error` when that is set."""

    engine: RuntimeKind = RuntimeKind.DOCKER
    runtime_info: RuntimeInfo = field(
        default_factory=lambda: RuntimeInfo("1.0", "Linux", "x86_64", rootless=False)
    )
    images: list[ImageSummary] = field(default_factory=list)
    containers: list[ContainerSummary] = field(default_factory=list)
    volumes: list[VolumeSummary] = field(default_factory=list)
    networks: list[NetworkSummary] = field(default_factory=list)
    stats: dict[str, ContainerStats] = field(default_factory=dict)
    usage: DiskUsage = field(default_factory=lambda: DiskUsage(()))
    pending_events: list[Event] = field(default_factory=list)
    error: ContainerRuntimeError | None = None
    closed: bool = False

    @property
    def kind(self) -> RuntimeKind:
        """Return the configured engine."""
        return self.engine

    def _check(self) -> None:
        if self.error is not None:
            raise self.error

    def ping(self) -> None:
        """Raise `error` if set."""
        self._check()

    def info(self) -> RuntimeInfo:
        """Return `runtime_info`."""
        self._check()
        return self.runtime_info

    def list_images(self) -> tuple[ImageSummary, ...]:
        """Return `images`."""
        self._check()
        return tuple(self.images)

    def list_containers(self) -> tuple[ContainerSummary, ...]:
        """Return `containers`."""
        self._check()
        return tuple(self.containers)

    def list_volumes(self) -> tuple[VolumeSummary, ...]:
        """Return `volumes`."""
        self._check()
        return tuple(self.volumes)

    def list_networks(self) -> tuple[NetworkSummary, ...]:
        """Return `networks`."""
        self._check()
        return tuple(self.networks)

    def container_stats(self, container_id: str) -> ContainerStats:
        """Return the sample stored for `container_id`."""
        self._check()
        try:
            return self.stats[container_id]
        except KeyError:
            raise NotFoundError(container_id) from None

    def disk_usage(self) -> DiskUsage:
        """Return `usage`."""
        self._check()
        return self.usage

    def events(self) -> EventStream:
        """Replay `pending_events`."""
        self._check()
        return EventStream(iter(self.pending_events), lambda: None)

    def close(self) -> None:
        """Record that the runtime was closed."""
        self.closed = True
