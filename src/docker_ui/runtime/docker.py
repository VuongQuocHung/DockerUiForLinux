"""Adapter from the Docker SDK to `ContainerRuntime`.

Lists use the SDK's low-level API (``client.api``), which costs one request
per list; the high-level collections inspect every object, which is too slow
for polling. See https://docker-py.readthedocs.io/en/stable/api.html.
"""

from __future__ import annotations

import io
import socket
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from docker.client import DockerClient
from docker.errors import APIError, DockerException
from docker.types import IPAMConfig, IPAMPool
from docker.utils import parse_repository_tag

from docker_ui.runtime import container_data, image_data, payload, volume_data
from docker_ui.runtime.base import (
    ContainerDetail,
    ContainerRuntime,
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
    PruneResult,
    RegistryAuth,
    RuntimeInfo,
    RuntimeKind,
    Subnet,
    TerminalSession,
    UnsupportedError,
    UsageGroup,
    UsageKind,
    VolumeDetail,
    VolumeSummary,
    VolumeUsage,
    compose_project,
    error_from,
)

_ACTIVE_STATES = ("running", "paused", "restarting")
_CHUNK = 65536
_HELPER_IMAGE = "docker-ui/volume-helper"
_EMPTY_TAR = bytes(1024)  # two zero blocks end a tar archive
_MOUNT = "/volume"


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

    def inspect_container(self, container_id: str) -> ContainerDetail:
        """Return the details of a container."""
        with translate_errors():
            data = self._client.api.inspect_container(container_id)
        return container_data.container_detail(data)

    def create_container(self, spec: ContainerSpec) -> str:
        """Create a container without starting it; return its ID."""
        with translate_errors():
            container = self._client.containers.create(
                spec.image, list(spec.command) or None, **_create_options(spec)
            )
        return str(container.id)

    def start_container(self, container_id: str) -> None:
        """Start a container."""
        with translate_errors():
            self._client.api.start(container_id)

    def stop_container(self, container_id: str) -> None:
        """Stop a container."""
        with translate_errors():
            self._client.api.stop(container_id)

    def remove_container(self, container_id: str) -> None:
        """Delete a container, stopping it first. Its volumes are kept."""
        with translate_errors():
            self._client.api.remove_container(container_id, force=True)

    def open_terminal(self, container_id: str, command: tuple[str, ...]) -> TerminalSession:
        """Run `command` interactively in a running container."""
        api = self._client.api
        with translate_errors():
            exec_id = api.exec_create(
                container_id,
                list(command),
                stdin=True,
                tty=True,
                environment=["TERM=xterm-256color"],
            )["Id"]
            stream = api.exec_start(exec_id, tty=True, socket=True)
            connection: socket.socket = getattr(stream, "_sock", stream)
            connection.settimeout(None)

        def resize(rows: int, columns: int) -> None:
            with translate_errors():
                api.exec_resize(exec_id, height=rows, width=columns)

        def release() -> None:
            # docker-py hangs the HTTP response on the socket; closing it first
            # keeps its finalizer from flushing an already closed file.
            response = getattr(stream, "_response", None)
            if response is not None:
                response.close()
            stream.close()

        return container_data.SocketTerminal(
            lambda: connection.recv(_CHUNK), connection, resize, release
        )

    def inspect_volume(self, name: str) -> VolumeDetail:
        """Return the details of a volume."""
        with translate_errors():
            data = self._client.api.inspect_volume(name)
        return volume_data.volume_detail(data)

    def volume_usage(self, name: str) -> VolumeUsage:
        """Return the usage of a volume, read from ``system df``."""
        with translate_errors():
            data = self._client.df()
        volumes = payload.sequence(data, "Volumes") or payload.sequence(
            data, "VolumeUsage", "Items"
        )
        for item in volumes:
            if payload.text(item, "Name") == name:
                size = payload.integer(item, "UsageData", "Size")
                references = payload.integer(item, "UsageData", "RefCount")
                return VolumeUsage(
                    size if size >= 0 else None, references if references >= 0 else None
                )
        return VolumeUsage(None, None)

    def volume_users(self, name: str) -> tuple[str, ...]:
        """Return the names of the containers mounting a volume."""
        with translate_errors():
            items = self._client.api.containers(all=True, filters={"volume": name})
        return tuple(self._container(item).name for item in items)

    def create_volume(
        self,
        name: str,
        driver: str,
        options: tuple[tuple[str, str], ...],
        labels: tuple[tuple[str, str], ...],
    ) -> str:
        """Create a volume and return its name."""
        with translate_errors():
            data = self._client.api.create_volume(
                name=name or None,
                driver=driver,
                driver_opts=dict(options) or None,
                labels=dict(labels) or None,
            )
        return payload.text(data, "Name")

    def remove_volume(self, name: str) -> None:
        """Delete a volume."""
        with translate_errors():
            self._client.api.remove_volume(name)

    def prune_volumes(self) -> PruneResult:
        """Delete every volume that no container references.

        Without the ``all`` filter the daemon only removes anonymous volumes.
        """
        with translate_errors():
            data = self._client.api.prune_volumes(filters={"all": True})
        return PruneResult(
            len(payload.sequence(data, "VolumesDeleted")),
            payload.integer(data, "SpaceReclaimed"),
        )

    def export_volume(self, name: str, path: Path) -> None:
        """Write the volume's content as a tar archive to `path`.

        The engine has no export API, so a container that mounts the volume is
        created, never started, and read through the archive endpoint.
        """
        with (
            translate_errors(),
            self._volume_helper(name) as helper,
            path.open("wb") as archive,
        ):
            chunks, _ = self._client.api.get_archive(helper, f"{_MOUNT}/.")
            for chunk in chunks:
                archive.write(chunk)

    def import_volume(self, name: str, path: Path) -> None:
        """Extract the tar archive at `path` over the volume's content."""
        with translate_errors():
            self._client.api.inspect_volume(name)  # never create it implicitly
            with self._volume_helper(name) as helper, path.open("rb") as archive:
                self._client.api.put_archive(helper, _MOUNT, archive)

    @contextmanager
    def _volume_helper(self, name: str) -> Iterator[str]:
        """Yield a stopped container that mounts the volume.

        It runs an empty image imported on the spot, so nothing is pulled.
        """
        api = self._client.api
        image = f"{_HELPER_IMAGE}:{uuid.uuid4().hex[:12]}"
        repository, tag = image.split(":")
        api.import_image_from_data(_EMPTY_TAR, repository=repository, tag=tag)
        try:
            container = api.create_container(
                image,
                command=["/unused"],
                host_config=api.create_host_config(binds=[f"{name}:{_MOUNT}"]),
                network_disabled=True,
            )["Id"]
            try:
                yield container
            finally:
                api.remove_container(container, force=True)
        finally:
            api.remove_image(image)

    def network_drivers(self) -> tuple[str, ...]:
        """Return the daemon's network plugins; ``overlay`` only in a swarm."""
        with translate_errors():
            data = self._client.info()
        swarm = payload.text(data, "Swarm", "LocalNodeState") == "active"
        hidden = {"host", "null"} if swarm else {"host", "null", "overlay"}
        return tuple(
            str(name) for name in payload.sequence(data, "Plugins", "Network") if name not in hidden
        )

    def supports_dns_update(self) -> bool:
        """Docker has no API to change a network."""
        return False

    def inspect_network(self, name: str) -> NetworkDetail:
        """Return the details of a network."""
        with translate_errors():
            data = self._client.api.inspect_network(name)
        return NetworkDetail(
            id=payload.text(data, "Id"),
            name=payload.text(data, "Name"),
            driver=payload.text(data, "Driver"),
            scope=payload.text(data, "Scope"),
            created=payload.timestamp(data.get("Created")),
            subnets=tuple(
                Subnet(
                    payload.text(item, "Subnet"),
                    payload.text(item, "Gateway"),
                    payload.text(item, "IPRange"),
                )
                for item in payload.sequence(data, "IPAM", "Config")
            ),
            internal=payload.boolean(data, "Internal"),
            ipv6=payload.boolean(data, "EnableIPv6"),
            options=volume_data.pairs(data, "Options"),
            labels=volume_data.pairs(data, "Labels"),
        )

    def network_containers(self, name: str) -> tuple[ContainerSummary, ...]:
        """Return the containers, running or not, attached to a network."""
        with translate_errors():
            items = self._client.api.containers(all=True, filters={"network": name})
        return tuple(self._container(item) for item in items)

    def create_network(self, spec: NetworkSpec) -> None:
        """Create a network."""
        options = dict(spec.options)
        if spec.mtu:
            options["com.docker.network.driver.mtu"] = str(spec.mtu)
        if spec.parent:
            options["parent"] = spec.parent
        if spec.mode:
            options[f"{spec.driver}_mode"] = spec.mode
        ipam = None
        if spec.subnet or spec.ipam_driver:
            pools = []
            if spec.subnet:
                pools.append(
                    IPAMPool(
                        subnet=spec.subnet,
                        gateway=spec.gateway or None,
                        iprange=spec.ip_range or None,
                    )
                )
            ipam = IPAMConfig(driver=spec.ipam_driver or "default", pool_configs=pools)
        with translate_errors():
            self._client.api.create_network(
                spec.name,
                driver=spec.driver,
                options=options or None,
                ipam=ipam,
                internal=spec.internal,
                labels=dict(spec.labels) or None,
                enable_ipv6=spec.ipv6 or None,
                attachable=spec.attachable or None,
            )

    def remove_network(self, name: str) -> None:
        """Delete a network."""
        with translate_errors():
            self._client.api.remove_network(name)

    def connect_network(
        self, network: str, container_id: str, address: str = "", aliases: tuple[str, ...] = ()
    ) -> None:
        """Attach a container."""
        ipv6 = ":" in address
        with translate_errors():
            self._client.api.connect_container_to_network(
                container_id,
                network,
                ipv4_address=None if ipv6 else address or None,
                ipv6_address=address if ipv6 else None,
                aliases=list(aliases) or None,
            )

    def disconnect_network(self, network: str, container_id: str) -> None:
        """Detach a container."""
        with translate_errors():
            self._client.api.disconnect_container_from_network(container_id, network)

    def update_network_dns(self, name: str, add: tuple[str, ...], remove: tuple[str, ...]) -> None:
        """Refuse: Docker has no API to change a network."""
        raise UnsupportedError("Docker cannot change an existing network")

    def prune_containers(self) -> PruneResult:
        """Delete all stopped containers."""
        with translate_errors():
            data = self._client.api.prune_containers()
        return _pruned(data, "ContainersDeleted")

    def prune_images(self) -> PruneResult:
        """Delete every image that no container uses."""
        with translate_errors():
            data = self._client.api.prune_images(filters={"dangling": False})
        return _pruned(data, "ImagesDeleted")

    def prune_build_cache(self) -> PruneResult:
        """Delete the unused build cache."""
        with translate_errors():
            data = self._client.api.prune_builds(all=True)
        return _pruned(data, "CachesDeleted")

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


def _pruned(data: Mapping[str, object], key: str) -> PruneResult:
    items = payload.sequence(data, key)
    # An untagged entry precedes each deleted image; count deletions only.
    deleted = [item for item in items if not payload.text(item, "Untagged")]
    return PruneResult(len(deleted), payload.integer(data, "SpaceReclaimed"))


def _create_options(spec: ContainerSpec) -> dict[str, Any]:
    """Map a `ContainerSpec` to the keyword arguments of ``containers.create``."""
    ports: dict[str, list[object]] = {}
    for port in spec.ports:
        host: object = port.host_port
        if port.host_ip:
            host = (port.host_ip, port.host_port)
        ports.setdefault(f"{port.container_port}/{port.protocol}", []).append(host)
    options: dict[str, Any] = {
        "name": spec.name,
        "environment": list(spec.env),
        "ports": ports,
        "volumes": [
            f"{mount.source}:{mount.target}:{'ro' if mount.read_only else 'rw'}"
            for mount in spec.mounts
        ],
        "network": spec.network,
        "entrypoint": list(spec.entrypoint),
        "user": spec.user,
        "working_dir": spec.working_dir,
        "labels": dict(spec.labels),
        "restart_policy": {"Name": spec.restart_policy} if spec.restart_policy else None,
        "privileged": spec.privileged,
        "tty": spec.tty,
        "stdin_open": spec.stdin_open,
        "mem_limit": spec.memory,
        "nano_cpus": int(spec.cpus * 1_000_000_000),
    }
    return {key: value for key, value in options.items() if value}
