"""An in-memory `ContainerRuntime` for service tests."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from docker_ui.runtime.base import (
    ContainerDetail,
    ContainerRuntime,
    ContainerRuntimeError,
    ContainerSpec,
    ContainerStats,
    ContainerSummary,
    DiskUsage,
    Event,
    EventStream,
    ImageDetail,
    ImageSummary,
    NetworkDetail,
    NetworkSpec,
    NetworkSummary,
    NotFoundError,
    PruneResult,
    RegistryAuth,
    RuntimeInfo,
    RuntimeKind,
    TerminalSession,
    UnsupportedError,
    VolumeDetail,
    VolumeSummary,
    VolumeUsage,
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
    details: dict[str, ImageDetail] = field(default_factory=dict)
    calls: list[tuple[object, ...]] = field(default_factory=list)
    container_details: dict[str, ContainerDetail] = field(default_factory=dict)
    failing: set[str] = field(default_factory=set)
    users: dict[str, tuple[str, ...]] = field(default_factory=dict)
    attached: dict[str, tuple[ContainerSummary, ...]] = field(default_factory=dict)
    drivers: tuple[str, ...] = ("bridge", "macvlan", "ipvlan")
    dns_update: bool = False
    dns_servers: tuple[str, ...] = ()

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

    def _record(self, *call: object) -> None:
        self._check()
        self.calls.append(call)

    def inspect_image(self, reference: str) -> ImageDetail:
        """Return the entry of `details`."""
        self._check()
        try:
            return self.details[reference]
        except KeyError:
            raise NotFoundError(reference) from None

    def pull_image(self, reference: str, auth: RegistryAuth | None = None) -> None:
        """Record the pull."""
        self._record("pull", reference, auth)

    def tag_image(self, reference: str, repository: str, tag: str) -> None:
        """Record the tag."""
        self._record("tag", reference, repository, tag)

    def remove_image(self, reference: str) -> None:
        """Record the removal."""
        self._record("remove_image", reference)

    def build_image(self, dockerfile: str, tag: str) -> None:
        """Record the build."""
        self._record("build", dockerfile, tag)

    def save_image(self, reference: str, path: Path) -> None:
        """Write the reference as the archive."""
        self._record("save", reference)
        path.write_text(reference, encoding="utf-8")

    def load_image(self, path: Path) -> tuple[str, ...]:
        """Return the reference written by `save_image`."""
        name = path.read_text(encoding="utf-8")
        self._record("load", name)
        return (name,)

    def inspect_container(self, container_id: str) -> ContainerDetail:
        """Return the entry of `container_details`."""
        self._check()
        try:
            return self.container_details[container_id]
        except KeyError:
            raise NotFoundError(container_id) from None

    def create_container(self, spec: ContainerSpec) -> str:
        """Record the creation; fail for names in `failing`."""
        self._record("create", spec)
        return "new-id"

    def _act(self, action: str, identifier: str) -> None:
        self._record(action, identifier)
        if identifier in self.failing:
            raise ContainerRuntimeError(f"cannot {action} {identifier}")

    def start_container(self, container_id: str) -> None:
        """Record the start."""
        self._act("start", container_id)

    def stop_container(self, container_id: str) -> None:
        """Record the stop."""
        self._act("stop", container_id)

    def remove_container(self, container_id: str) -> None:
        """Record the removal."""
        self._act("remove", container_id)

    def open_terminal(self, container_id: str, command: tuple[str, ...]) -> TerminalSession:
        """Not available in tests."""
        raise UnsupportedError("no terminal")

    def inspect_volume(self, name: str) -> VolumeDetail:
        """Describe a volume of `volumes`."""
        self._check()
        for volume in self.volumes:
            if volume.name == name:
                return VolumeDetail(name, volume.driver, "/m", None, "local", (), ())
        raise NotFoundError(name)

    def volume_usage(self, name: str) -> VolumeUsage:
        """Report nothing."""
        return VolumeUsage(None, None)

    def volume_users(self, name: str) -> tuple[str, ...]:
        """Return the entry of `users`."""
        self._check()
        return self.users.get(name, ())

    def create_volume(
        self,
        name: str,
        driver: str,
        options: tuple[tuple[str, str], ...],
        labels: tuple[tuple[str, str], ...],
    ) -> str:
        """Record and add the volume."""
        self._record("create_volume", name, driver, options, labels)
        self.volumes.append(VolumeSummary(name or "generated", driver))
        return name or "generated"

    def remove_volume(self, name: str) -> None:
        """Record the removal."""
        self._act("remove_volume", name)

    def prune_volumes(self) -> PruneResult:
        """Record the prune."""
        self._record("prune_volumes")
        return PruneResult(2, 100)

    def export_volume(self, name: str, path: Path) -> None:
        """Write the name as the archive."""
        self._record("export_volume", name)
        path.write_text(name, encoding="utf-8")

    def import_volume(self, name: str, path: Path) -> None:
        """Record what arrived."""
        self._record("import_volume", name, path.read_text(encoding="utf-8"))

    def network_drivers(self) -> tuple[str, ...]:
        """Return `drivers`."""
        self._check()
        return self.drivers

    def supports_dns_update(self) -> bool:
        """Return `dns_update`."""
        return self.dns_update

    def inspect_network(self, name: str) -> NetworkDetail:
        """Describe a network."""
        self._check()
        return NetworkDetail(
            name, name, "bridge", "local", None, (), False, False, (), (), self.dns_servers
        )

    def network_containers(self, name: str) -> tuple[ContainerSummary, ...]:
        """Return the entry of `attached`."""
        self._check()
        return self.attached.get(name, ())

    def create_network(self, spec: NetworkSpec) -> None:
        """Record the creation."""
        self._record("create_network", spec)

    def remove_network(self, name: str) -> None:
        """Record the removal."""
        self._act("remove_network", name)

    def connect_network(
        self, network: str, container_id: str, address: str = "", aliases: tuple[str, ...] = ()
    ) -> None:
        """Record the connection."""
        self._record("connect", network, container_id, address, aliases)

    def disconnect_network(self, network: str, container_id: str) -> None:
        """Record the disconnection."""
        self._record("disconnect", network, container_id)

    def update_network_dns(self, name: str, add: tuple[str, ...], remove: tuple[str, ...]) -> None:
        """Record the update."""
        self._record("dns", name, add, remove)

    def prune_containers(self) -> PruneResult:
        """Record the prune."""
        self._record("prune_containers")
        return PruneResult(1, 10)

    def prune_images(self) -> PruneResult:
        """Record the prune."""
        self._record("prune_images")
        return PruneResult(2, 20)

    def prune_build_cache(self) -> PruneResult:
        """Record the prune."""
        self._record("prune_build_cache")
        return PruneResult(3, 30)

    def close(self) -> None:
        """Record that the runtime was closed."""
        self.closed = True
