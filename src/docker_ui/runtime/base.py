"""The runtime-neutral interface, its data transfer objects and its errors.

``docker.py`` and ``podman.py`` adapt their SDK to `ContainerRuntime`, so the
rest of the application never sees an SDK type or an SDK exception.

This stage defines the read operations. Operations that change resources are
added to the interface by the stage that builds the matching resource module.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from urllib.parse import urlsplit


class RuntimeKind(StrEnum):
    """Which container engine an endpoint belongs to."""

    DOCKER = "docker"
    PODMAN = "podman"


class RuntimeMode(StrEnum):
    """Whether the engine runs as the user or as the system."""

    ROOTLESS = "rootless"
    ROOTFUL = "rootful"


class ContainerRuntimeError(Exception):
    """Base class of every error raised by a `ContainerRuntime`."""


class RuntimeUnavailableError(ContainerRuntimeError):
    """The daemon could not be reached."""


class PermissionRequiredError(ContainerRuntimeError):
    """The current session is not allowed to perform the operation."""


class NotFoundError(ContainerRuntimeError):
    """The requested resource does not exist."""


class InUseError(ContainerRuntimeError):
    """The daemon refused because the resource conflicts with its current state."""


class UnsupportedError(ContainerRuntimeError):
    """The engine does not offer the operation."""


_STATUS_ERRORS: dict[int, type[ContainerRuntimeError]] = {
    401: PermissionRequiredError,
    403: PermissionRequiredError,
    404: NotFoundError,
    409: InUseError,
    501: UnsupportedError,
}


def error_from(
    cause: BaseException, status: int | None = None, message: str = ""
) -> ContainerRuntimeError:
    """Translate an SDK or transport failure into a `ContainerRuntimeError`.

    Args:
        cause: the exception the SDK raised.
        status: the HTTP status of the daemon's answer, or None when there
            was no answer.
        message: the daemon's explanation; defaults to the cause's text.
    """
    message = message or str(cause)
    if _is_permission_denied(cause):
        return PermissionRequiredError(message)
    if status is None:
        return RuntimeUnavailableError(message)
    return _STATUS_ERRORS.get(status, ContainerRuntimeError)(message)


def _is_permission_denied(cause: BaseException) -> bool:
    """Look for an EACCES hidden inside the SDKs' layers of wrapping."""
    pending: list[object] = [cause]
    seen: set[int] = set()
    while pending:
        item = pending.pop()
        if not isinstance(item, BaseException) or id(item) in seen:
            continue
        if isinstance(item, PermissionError):
            return True
        seen.add(id(item))
        pending += [item.__cause__, item.__context__, getattr(item, "reason", None), *item.args]
    return False


def compose_project(labels: Mapping[str, object]) -> str | None:
    """Return the compose project named by a container's labels, if any."""
    for key in ("com.docker.compose.project", "io.podman.compose.project"):
        value = labels.get(key)
        if isinstance(value, str) and value:
            return value
    return None


@dataclass(frozen=True, slots=True)
class TlsConfig:
    """TLS material for a TCP endpoint. Holds file paths, never key contents."""

    ca_cert: Path | None = None
    client_cert: Path | None = None
    client_key: Path | None = None
    skip_verify: bool = False

    def __post_init__(self) -> None:
        """Reject a client certificate without its key, or the reverse."""
        if (self.client_cert is None) != (self.client_key is None):
            raise ValueError("The client certificate and client key must be given together")


@dataclass(frozen=True, slots=True)
class Endpoint:
    """Where and how to reach one daemon."""

    runtime: RuntimeKind
    url: str
    tls: TlsConfig | None = None
    identity: Path | None = None

    def __post_init__(self) -> None:
        """Validate the URL scheme and the options that depend on it."""
        if self.scheme not in ("unix", "tcp", "ssh"):
            raise ValueError("The endpoint must start with unix://, tcp:// or ssh://")
        if urlsplit(self.url).password is not None:
            # Endpoints are displayed and logged, so they must not carry secrets.
            raise ValueError("The endpoint must not contain a password")
        if self.tls is not None and self.scheme != "tcp":
            raise ValueError("TLS applies to tcp:// endpoints only")
        if self.identity is not None and self.scheme != "ssh":
            raise ValueError("An identity file applies to ssh:// endpoints only")

    @property
    def scheme(self) -> str:
        """Return the URL scheme of the endpoint."""
        return urlsplit(self.url).scheme


@dataclass(frozen=True, slots=True)
class RuntimeInfo:
    """What the ``info`` API reports about a daemon.

    ``disk_total`` and ``disk_used`` are None when the daemon does not report
    the capacity of its storage directory.
    """

    server_version: str
    operating_system: str
    architecture: str
    rootless: bool
    disk_total: int | None = None
    disk_used: int | None = None


@dataclass(frozen=True, slots=True)
class ImageSummary:
    """One row of the image list."""

    id: str
    tags: tuple[str, ...]
    size: int
    created: datetime | None


@dataclass(frozen=True, slots=True)
class ContainerSummary:
    """One row of the container list, running or not."""

    id: str
    name: str
    image: str
    state: str
    compose_project: str | None
    created: datetime | None
    image_id: str = ""


@dataclass(frozen=True, slots=True)
class RegistryAuth:
    """Credentials for one pull. ``repr`` leaves the password out."""

    username: str
    password: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class Healthcheck:
    """An image's health probe. Times are in seconds, 0 meaning the default."""

    test: tuple[str, ...]
    interval: int = 0
    timeout: int = 0
    retries: int = 0


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    """One build step recorded in an image."""

    created: datetime | None
    command: str
    size: int


@dataclass(frozen=True, slots=True)
class ImageConfig:
    """The metadata of an image config, the part a rebuild can change."""

    labels: tuple[tuple[str, str], ...] = ()
    env: tuple[str, ...] = ()
    cmd: tuple[str, ...] = ()
    entrypoint: tuple[str, ...] = ()
    user: str = ""
    working_dir: str = ""
    exposed_ports: tuple[str, ...] = ()
    volumes: tuple[str, ...] = ()
    stop_signal: str = ""
    healthcheck: Healthcheck | None = None


@dataclass(frozen=True, slots=True)
class ImageDetail:
    """Everything ``image inspect`` and ``history`` report."""

    id: str
    tags: tuple[str, ...]
    digests: tuple[str, ...]
    architecture: str
    os: str
    variant: str
    created: datetime | None
    size: int
    layers: tuple[str, ...]
    history: tuple[HistoryEntry, ...]
    config: ImageConfig


@dataclass(frozen=True, slots=True)
class PortMapping:
    """A published or exposed container port. `host_port` None publishes nothing."""

    container_port: int
    protocol: str = "tcp"
    host_port: int | None = None
    host_ip: str = ""


@dataclass(frozen=True, slots=True)
class MountSpec:
    """A volume name or host path mounted into a container."""

    source: str
    target: str
    read_only: bool = False


@dataclass(frozen=True, slots=True)
class ContainerSpec:  # pylint: disable=too-many-instance-attributes
    """How to create a container. Empty values keep the image's defaults.

    ``env`` may hold secrets, so ``repr`` leaves it out.
    """

    image: str
    name: str = ""
    env: tuple[str, ...] = field(default=(), repr=False)
    ports: tuple[PortMapping, ...] = ()
    mounts: tuple[MountSpec, ...] = ()
    network: str = ""
    command: tuple[str, ...] = ()
    entrypoint: tuple[str, ...] = ()
    user: str = ""
    working_dir: str = ""
    labels: tuple[tuple[str, str], ...] = ()
    restart_policy: str = ""
    privileged: bool = False
    tty: bool = False
    stdin_open: bool = False
    memory: int = 0
    cpus: float = 0.0


@dataclass(frozen=True, slots=True)
class NetworkAttachment:
    """A network a container is connected to."""

    name: str
    address: str = ""
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ContainerDetail:
    """``container inspect``: state plus the settings it was created with."""

    id: str
    name: str
    image_id: str
    state: str
    health: str
    exit_code: int
    created: datetime | None
    started: datetime | None
    compose_project: str | None
    networks: tuple[NetworkAttachment, ...]
    spec: ContainerSpec


class TerminalSession(ABC):
    """An interactive process in a container, with a pseudo-terminal."""

    @abstractmethod
    def read(self) -> bytes:
        """Block for output; empty bytes mean the process has ended."""

    @abstractmethod
    def write(self, data: bytes) -> None:
        """Send keyboard input."""

    @abstractmethod
    def resize(self, rows: int, columns: int) -> None:
        """Tell the process the size of the terminal."""

    @abstractmethod
    def close(self) -> None:
        """End the session; a blocked `read` returns."""


@dataclass(frozen=True, slots=True)
class VolumeSummary:
    """One row of the volume list."""

    name: str
    driver: str


@dataclass(frozen=True, slots=True)
class VolumeDetail:
    """``volume inspect``."""

    name: str
    driver: str
    mountpoint: str
    created: datetime | None
    scope: str
    labels: tuple[tuple[str, str], ...]
    options: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class VolumeUsage:
    """Size and reference count, None where the engine cannot tell."""

    size: int | None
    references: int | None


@dataclass(frozen=True, slots=True)
class PruneResult:
    """What a prune removed."""

    removed: int
    reclaimed: int


@dataclass(frozen=True, slots=True)
class NetworkSummary:
    """One row of the network list."""

    id: str
    name: str
    driver: str


@dataclass(frozen=True, slots=True)
class Subnet:
    """One address block of a network. `ip_range` is a CIDR inside it."""

    subnet: str
    gateway: str = ""
    ip_range: str = ""


@dataclass(frozen=True, slots=True)
class NetworkDetail:
    """``network inspect``."""

    id: str
    name: str
    driver: str
    scope: str
    created: datetime | None
    subnets: tuple[Subnet, ...]
    internal: bool
    ipv6: bool
    options: tuple[tuple[str, str], ...]
    labels: tuple[tuple[str, str], ...]
    dns_servers: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class NetworkSpec:  # pylint: disable=too-many-instance-attributes
    """How to create a network. Empty values keep the engine's defaults."""

    name: str
    driver: str = "bridge"
    subnet: str = ""
    gateway: str = ""
    ip_range: str = ""
    internal: bool = False
    ipv6: bool = False
    labels: tuple[tuple[str, str], ...] = ()
    ipam_driver: str = ""
    options: tuple[tuple[str, str], ...] = ()
    mtu: int = 0
    parent: str = ""
    mode: str = ""
    attachable: bool = False


@dataclass(frozen=True, slots=True)
class ContainerStats:
    """A single resource-usage sample of a running container.

    ``cpu_percent`` uses 100 for one fully busy core, and is None when it
    cannot be known yet. The network and block counters are totals since the
    container started.
    """

    cpu_percent: float | None
    memory_used: int
    memory_limit: int
    network_received: int
    network_sent: int
    block_read: int
    block_written: int


class UsageKind(StrEnum):
    """A storage category reported by ``system df``."""

    IMAGES = "images"
    CONTAINERS = "containers"
    VOLUMES = "volumes"
    BUILD_CACHE = "build_cache"


@dataclass(frozen=True, slots=True)
class UsageGroup:
    """Storage used by one category. Sizes are in bytes."""

    kind: UsageKind
    total: int
    active: int
    size: int
    reclaimable: int


@dataclass(frozen=True, slots=True)
class DiskUsage:
    """Result of ``system df``: only the categories the engine reports."""

    groups: tuple[UsageGroup, ...]


@dataclass(frozen=True, slots=True)
class Event:
    """One entry of the ``system events`` stream."""

    time: datetime | None
    kind: str
    action: str
    name: str


class EventStream:
    """A live event stream that another thread can stop.

    Iterating blocks until the next event arrives, so it belongs on a worker
    thread; `close` ends the iteration.
    """

    def __init__(self, events: Iterator[Event], close: Callable[[], None]) -> None:
        """Wrap an event iterator and the function that stops its source."""
        self._events = events
        self._close = close

    def __iter__(self) -> Iterator[Event]:
        """Return the underlying event iterator."""
        return self._events

    def close(self) -> None:
        """Stop the stream."""
        self._close()


class ContainerRuntime(ABC):
    """A connected Docker or Podman daemon.

    Every method may block on network I/O, so callers run them off the GTK
    main thread. Every failure is raised as a `ContainerRuntimeError`.
    """

    @property
    @abstractmethod
    def kind(self) -> RuntimeKind:
        """Return the engine behind this connection."""

    @abstractmethod
    def ping(self) -> None:
        """Check that the daemon answers."""

    @abstractmethod
    def info(self) -> RuntimeInfo:
        """Return the daemon's version and platform."""

    @abstractmethod
    def list_images(self) -> tuple[ImageSummary, ...]:
        """Return the images stored by the daemon."""

    @abstractmethod
    def list_containers(self) -> tuple[ContainerSummary, ...]:
        """Return all containers, including stopped ones."""

    @abstractmethod
    def list_volumes(self) -> tuple[VolumeSummary, ...]:
        """Return the volumes."""

    @abstractmethod
    def list_networks(self) -> tuple[NetworkSummary, ...]:
        """Return the networks."""

    @abstractmethod
    def container_stats(self, container_id: str) -> ContainerStats:
        """Return one usage sample of a container."""

    @abstractmethod
    def disk_usage(self) -> DiskUsage:
        """Return storage usage (``system df``). This call can be slow."""

    @abstractmethod
    def events(self) -> EventStream:
        """Open the live ``system events`` stream."""

    @abstractmethod
    def inspect_image(self, reference: str) -> ImageDetail:
        """Return the details of the image named by a tag or ID."""

    @abstractmethod
    def pull_image(self, reference: str, auth: RegistryAuth | None = None) -> None:
        """Pull `reference` (with its registry host, tag or digest)."""

    @abstractmethod
    def tag_image(self, reference: str, repository: str, tag: str) -> None:
        """Add ``repository:tag`` to an image."""

    @abstractmethod
    def remove_image(self, reference: str) -> None:
        """Remove one tag, or the image itself when given its ID."""

    @abstractmethod
    def build_image(self, dockerfile: str, tag: str) -> None:
        """Build an image from a Dockerfile that needs no build context."""

    @abstractmethod
    def save_image(self, reference: str, path: Path) -> None:
        """Write the image as a tar archive to `path`."""

    @abstractmethod
    def load_image(self, path: Path) -> tuple[str, ...]:
        """Load an image archive; return the names or IDs it contained."""

    @abstractmethod
    def inspect_container(self, container_id: str) -> ContainerDetail:
        """Return the details of a container."""

    @abstractmethod
    def create_container(self, spec: ContainerSpec) -> str:
        """Create a container without starting it; return its ID."""

    @abstractmethod
    def start_container(self, container_id: str) -> None:
        """Start a container."""

    @abstractmethod
    def stop_container(self, container_id: str) -> None:
        """Stop a container; stopping a stopped one is not an error."""

    @abstractmethod
    def remove_container(self, container_id: str) -> None:
        """Delete a container, stopping it first. Its volumes are kept."""

    @abstractmethod
    def open_terminal(self, container_id: str, command: tuple[str, ...]) -> TerminalSession:
        """Run `command` interactively in a running container."""

    @abstractmethod
    def inspect_volume(self, name: str) -> VolumeDetail:
        """Return the details of a volume."""

    @abstractmethod
    def volume_usage(self, name: str) -> VolumeUsage:
        """Return the usage of a volume. This call can be slow."""

    @abstractmethod
    def volume_users(self, name: str) -> tuple[str, ...]:
        """Return the names of the containers, running or not, mounting a volume."""

    @abstractmethod
    def create_volume(
        self,
        name: str,
        driver: str,
        options: tuple[tuple[str, str], ...],
        labels: tuple[tuple[str, str], ...],
    ) -> str:
        """Create a volume; an empty name lets the engine choose. Return the name."""

    @abstractmethod
    def remove_volume(self, name: str) -> None:
        """Delete a volume that no container uses."""

    @abstractmethod
    def prune_volumes(self) -> PruneResult:
        """Delete every volume that no container references."""

    @abstractmethod
    def export_volume(self, name: str, path: Path) -> None:
        """Write the volume's content as a tar archive to `path`."""

    @abstractmethod
    def import_volume(self, name: str, path: Path) -> None:
        """Extract the tar archive at `path` over the volume's content."""

    @abstractmethod
    def network_drivers(self) -> tuple[str, ...]:
        """Return the drivers a network can be created with on this daemon."""

    @abstractmethod
    def supports_dns_update(self) -> bool:
        """Tell whether the DNS servers of an existing network can be changed."""

    @abstractmethod
    def inspect_network(self, name: str) -> NetworkDetail:
        """Return the details of a network."""

    @abstractmethod
    def network_containers(self, name: str) -> tuple[ContainerSummary, ...]:
        """Return the containers, running or not, attached to a network."""

    @abstractmethod
    def create_network(self, spec: NetworkSpec) -> None:
        """Create a network."""

    @abstractmethod
    def remove_network(self, name: str) -> None:
        """Delete a network."""

    @abstractmethod
    def connect_network(
        self, network: str, container_id: str, address: str = "", aliases: tuple[str, ...] = ()
    ) -> None:
        """Attach a container, optionally with an address and aliases."""

    @abstractmethod
    def disconnect_network(self, network: str, container_id: str) -> None:
        """Detach a container."""

    @abstractmethod
    def update_network_dns(self, name: str, add: tuple[str, ...], remove: tuple[str, ...]) -> None:
        """Add and remove DNS servers.

        Raises:
            UnsupportedError: the engine cannot change a network.
        """

    @abstractmethod
    def prune_containers(self) -> PruneResult:
        """Delete all stopped containers."""

    @abstractmethod
    def prune_images(self) -> PruneResult:
        """Delete every image that no container uses, tagged ones included."""

    @abstractmethod
    def prune_build_cache(self) -> PruneResult:
        """Delete the unused build cache.

        Raises:
            UnsupportedError: the engine has no build cache to prune.
        """

    @abstractmethod
    def close(self) -> None:
        """Release the connection."""
