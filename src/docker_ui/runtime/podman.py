"""Adapter from the Podman SDK to `ContainerRuntime`.

The daemon speaks the libpod API, whose JSON differs from Docker's:
https://docs.podman.io/en/latest/_static/api.html. Where podman-py offers no
suitable method (stats samples, a cancellable event stream), the request goes
through the SDK's own HTTP client, ``client.api``.
"""

from __future__ import annotations

import io
import ipaddress
import json
import socket
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from podman import PodmanClient
from podman.api import encode_auth_header
from podman.errors import APIError, DockerException, PodmanError

from docker_ui.runtime import container_data, image_data, payload, volume_data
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

_CHUNK = 1024 * 1024
_CPU_PERIOD = 100_000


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

    def inspect_image(self, reference: str) -> ImageDetail:
        """Return the details of the image named by a tag or ID."""
        path = f"/images/{quote_plus(reference)}"
        data = self._request("get", f"{path}/json").json()
        history = self._request("get", f"{path}/history").json()
        return image_data.image_detail(data, image_data.history_entries(history))

    def pull_image(self, reference: str, auth: RegistryAuth | None = None) -> None:
        """Pull `reference` (with its registry host, tag or digest).

        podman-py's ``pull`` cannot take a digest reference, so the libpod
        endpoint is called directly.
        """
        headers = {}
        if auth is not None:
            credentials = {"username": auth.username, "password": auth.password}
            headers["X-Registry-Auth"] = encode_auth_header(credentials).decode()
        response = self._request(
            "post",
            "/images/pull",
            params={"reference": reference, "policy": "always"},
            headers=headers,
            stream=True,
        )
        self._check_lines(response)

    def tag_image(self, reference: str, repository: str, tag: str) -> None:
        """Add ``repository:tag`` to an image."""
        self._request(
            "post",
            f"/images/{quote_plus(reference)}/tag",
            params={"repo": repository, "tag": tag},
        )

    def remove_image(self, reference: str) -> None:
        """Remove one tag, or the image itself when given its ID."""
        self._request("delete", f"/images/{quote_plus(reference)}")

    def build_image(self, dockerfile: str, tag: str) -> None:
        """Build an image from a Dockerfile that needs no build context."""
        with translate_errors():
            self._client.images.build(fileobj=io.StringIO(dockerfile), tag=tag, rm=True)

    def save_image(self, reference: str, path: Path) -> None:
        """Write the image as a tar archive to `path`."""
        response = self._request(
            "get",
            f"/images/{quote_plus(reference)}/get",
            params={"format": "docker-archive"},
            stream=True,
        )
        with translate_errors(), path.open("wb") as archive:
            for chunk in response.iter_content(chunk_size=_CHUNK):
                archive.write(chunk)

    def load_image(self, path: Path) -> tuple[str, ...]:
        """Load an image archive; return the names or IDs it contained."""
        with translate_errors(), path.open("rb") as archive:
            response = self._request(
                "post",
                "/images/load",
                data=archive,
                headers={"Content-Type": "application/x-tar"},
            )
            names = payload.sequence(response.json(), "Names")
        return tuple(str(name) for name in names)

    def inspect_container(self, container_id: str) -> ContainerDetail:
        """Return the details of a container."""
        data = self._request("get", f"/containers/{quote_plus(container_id)}/json").json()
        return container_data.container_detail(data)

    def create_container(self, spec: ContainerSpec) -> str:
        """Create a container without starting it; return its ID.

        podman-py's ``create`` silently drops some options, so the libpod
        ``SpecGenerator`` is sent as it is documented.
        """
        response = self._request(
            "post",
            "/containers/create",
            data=json.dumps(_spec_generator(spec)),
            headers={"Content-Type": "application/json"},
        )
        return payload.text(response.json(), "Id")

    def start_container(self, container_id: str) -> None:
        """Start a container."""
        self._request("post", f"/containers/{quote_plus(container_id)}/start")

    def stop_container(self, container_id: str) -> None:
        """Stop a container."""
        with translate_errors():
            response = self._client.api.post(f"/containers/{quote_plus(container_id)}/stop")
            if response.status_code != 304:  # already stopped
                response.raise_for_status()

    def remove_container(self, container_id: str) -> None:
        """Delete a container, stopping it first. Its volumes are kept."""
        self._request("delete", f"/containers/{quote_plus(container_id)}", params={"force": True})

    def open_terminal(self, container_id: str, command: tuple[str, ...]) -> TerminalSession:
        """Run `command` interactively in a running container."""
        options = {
            "AttachStdin": True,
            "AttachStdout": True,
            "AttachStderr": True,
            "Tty": True,
            "Cmd": list(command),
            "Env": ["TERM=xterm-256color"],
        }
        created = self._request(
            "post",
            f"/containers/{quote_plus(container_id)}/exec",
            data=json.dumps(options),
            headers={"Content-Type": "application/json"},
        )
        exec_id = payload.text(created.json(), "Id")
        response = self._request(
            "post",
            f"/exec/{exec_id}/start",
            data=json.dumps({"Detach": False, "Tty": True}),
            headers={
                "Content-Type": "application/json",
                "Connection": "Upgrade",
                "Upgrade": "tcp",
            },
            stream=True,
        )
        # The upgraded stream is read through the response's buffer, which may
        # already hold output that arrived with the headers.
        buffered = response.raw._fp.fp  # pylint: disable=protected-access
        connection: socket.socket = buffered.raw._sock  # pylint: disable=protected-access
        connection.settimeout(None)

        def resize(rows: int, columns: int) -> None:
            self._request("post", f"/exec/{exec_id}/resize", params={"h": rows, "w": columns})

        return container_data.SocketTerminal(
            lambda: buffered.read1(_CHUNK), connection, resize, response.close
        )

    def inspect_volume(self, name: str) -> VolumeDetail:
        """Return the details of a volume."""
        data = self._request("get", f"/volumes/{quote_plus(name)}/json").json()
        return volume_data.volume_detail(data)

    def volume_usage(self, name: str) -> VolumeUsage:
        """Return the usage of a volume, read from ``system df``."""
        with translate_errors():
            data = self._client.df()
        for item in payload.sequence(data, "Volumes"):
            if payload.text(item, "VolumeName") == name:
                return VolumeUsage(
                    payload.optional_integer(item, "Size"),
                    payload.optional_integer(item, "Links"),
                )
        return VolumeUsage(None, None)

    def volume_users(self, name: str) -> tuple[str, ...]:
        """Return the names of the containers mounting a volume."""
        return tuple(item.name for item in self._containers_where("volume", name))

    def create_volume(
        self,
        name: str,
        driver: str,
        options: tuple[tuple[str, str], ...],
        labels: tuple[tuple[str, str], ...],
    ) -> str:
        """Create a volume and return its name."""
        body = {"Name": name, "Driver": driver, "Options": dict(options), "Labels": dict(labels)}
        response = self._request(
            "post",
            "/volumes/create",
            data=json.dumps({key: value for key, value in body.items() if value}),
            headers={"Content-Type": "application/json"},
        )
        return payload.text(response.json(), "Name")

    def remove_volume(self, name: str) -> None:
        """Delete a volume."""
        self._request("delete", f"/volumes/{quote_plus(name)}")

    def prune_volumes(self) -> PruneResult:
        """Delete every volume that no container references."""
        return _pruned(self._request("post", "/volumes/prune").json())

    def export_volume(self, name: str, path: Path) -> None:
        """Write the volume's content as a tar archive to `path`."""
        with self._volume_archive_api(name):
            response = self._request("get", f"/volumes/{quote_plus(name)}/export", stream=True)
        with translate_errors(), path.open("wb") as archive:
            for chunk in response.iter_content(chunk_size=_CHUNK):
                archive.write(chunk)

    def import_volume(self, name: str, path: Path) -> None:
        """Extract the tar archive at `path` over the volume's content."""
        with self._volume_archive_api(name), translate_errors(), path.open("rb") as archive:
            self._request(
                "post",
                f"/volumes/{quote_plus(name)}/import",
                data=archive,
                headers={"Content-Type": "application/x-tar"},
            )

    @contextmanager
    def _volume_archive_api(self, name: str) -> Iterator[None]:
        """Explain the 404 of a Podman older than 5.6, which lacks the endpoints."""
        try:
            yield
        except NotFoundError as error:
            self.inspect_volume(name)  # raises if it is the volume that is missing
            raise UnsupportedError(
                "Exporting and importing volumes needs Podman 5.6 or newer"
            ) from error

    def network_drivers(self) -> tuple[str, ...]:
        """Return the service's network plugins."""
        with translate_errors():
            data = self._client.info()
        return tuple(str(name) for name in payload.sequence(data, "plugins", "network"))

    def supports_dns_update(self) -> bool:
        """Only the netavark backend can change a network."""
        with translate_errors():
            data = self._client.info()
        return payload.text(data, "host", "networkBackend") == "netavark"

    def inspect_network(self, name: str) -> NetworkDetail:
        """Return the details of a network."""
        data = self._request("get", f"/networks/{quote_plus(name)}/json").json()
        return NetworkDetail(
            id=payload.text(data, "id"),
            name=payload.text(data, "name"),
            driver=payload.text(data, "driver"),
            scope="local",
            created=payload.timestamp(payload.text(data, "created")),
            subnets=tuple(
                Subnet(
                    payload.text(item, "subnet"),
                    payload.text(item, "gateway"),
                    "-".join(
                        part
                        for part in (
                            payload.text(item, "lease_range", "start_ip"),
                            payload.text(item, "lease_range", "end_ip"),
                        )
                        if part
                    ),
                )
                for item in payload.sequence(data, "subnets")
            ),
            internal=payload.boolean(data, "internal"),
            ipv6=payload.boolean(data, "ipv6_enabled"),
            options=volume_data.pairs(data, "options"),
            labels=volume_data.pairs(data, "labels"),
            dns_servers=tuple(str(item) for item in payload.sequence(data, "network_dns_servers")),
        )

    def network_containers(self, name: str) -> tuple[ContainerSummary, ...]:
        """Return the containers, running or not, attached to a network."""
        return self._containers_where("network", name)

    def create_network(self, spec: NetworkSpec) -> None:
        """Create a network."""
        self._post_json("/networks/create", _network_body(spec))

    def remove_network(self, name: str) -> None:
        """Delete a network."""
        self._request("delete", f"/networks/{quote_plus(name)}")

    def connect_network(
        self, network: str, container_id: str, address: str = "", aliases: tuple[str, ...] = ()
    ) -> None:
        """Attach a container."""
        body: dict[str, object] = {"container": container_id}
        if address:
            body["static_ips"] = [address]
        if aliases:
            body["aliases"] = list(aliases)
        self._post_json(f"/networks/{quote_plus(network)}/connect", body)

    def disconnect_network(self, network: str, container_id: str) -> None:
        """Detach a container."""
        self._post_json(f"/networks/{quote_plus(network)}/disconnect", {"Container": container_id})

    def update_network_dns(self, name: str, add: tuple[str, ...], remove: tuple[str, ...]) -> None:
        """Add and remove DNS servers."""
        body = {"adddnsservers": list(add), "removednsservers": list(remove)}
        self._post_json(f"/networks/{quote_plus(name)}/update", body)

    def prune_containers(self) -> PruneResult:
        """Delete all stopped containers."""
        return _pruned(self._request("post", "/containers/prune").json())

    def prune_images(self) -> PruneResult:
        """Delete every image that no container uses."""
        return _pruned(self._request("post", "/images/prune", params={"all": True}).json())

    def prune_build_cache(self) -> PruneResult:
        """Refuse: ``system df`` of Podman reports no build cache."""
        raise UnsupportedError("Podman has no build cache to delete")

    def _post_json(self, path: str, body: Mapping[str, object]) -> Any:
        return self._request(
            "post",
            path,
            data=json.dumps(body),
            headers={"Content-Type": "application/json"},
        )

    def _containers_where(self, name: str, value: str) -> tuple[ContainerSummary, ...]:
        response = self._request(
            "get",
            "/containers/json",
            params={"all": True, "filters": json.dumps({name: [value]})},
        )
        return tuple(self._container(item) for item in response.json() or [])

    def _request(self, method: str, path: str, **options: Any) -> Any:
        """Call a libpod endpoint and raise the translated error on failure."""
        with translate_errors():
            response = getattr(self._client.api, method)(path, **options)
            response.raise_for_status()
        return response

    def _check_lines(self, response: Any) -> None:
        with translate_errors():
            for line in response.iter_lines():
                if line:
                    image_data.check_stream(json.loads(line))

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
            image_id=payload.text(item, "ImageID"),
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


def _spec_generator(spec: ContainerSpec) -> dict[str, object]:
    """Map a `ContainerSpec` to libpod's ``SpecGenerator``."""
    volumes, mounts = [], []
    for mount in spec.mounts:
        options = ["ro"] if mount.read_only else ["rw"]
        if mount.source.startswith("/"):
            mounts.append(
                {
                    "type": "bind",
                    "source": mount.source,
                    "destination": mount.target,
                    "options": ["rbind", *options],
                }
            )
        else:
            volumes.append({"Name": mount.source, "Dest": mount.target, "Options": options})
    limits: dict[str, object] = {}
    if spec.memory:
        limits["memory"] = {"limit": spec.memory}
    if spec.cpus:
        limits["cpu"] = {"period": _CPU_PERIOD, "quota": int(spec.cpus * _CPU_PERIOD)}
    body: dict[str, object] = {
        "image": spec.image,
        "name": spec.name,
        "command": list(spec.command),
        "entrypoint": list(spec.entrypoint),
        "env": dict(item.split("=", 1) for item in spec.env if "=" in item),
        "user": spec.user,
        "work_dir": spec.working_dir,
        "labels": dict(spec.labels),
        "portmappings": [
            {
                "container_port": port.container_port,
                "host_port": port.host_port or 0,  # 0 lets Podman choose
                "host_ip": port.host_ip,
                "protocol": port.protocol,
            }
            for port in spec.ports
        ],
        "volumes": volumes,
        "mounts": mounts,
        "restart_policy": spec.restart_policy,
        "privileged": spec.privileged,
        "terminal": spec.tty,
        "stdin": spec.stdin_open,
        "resource_limits": limits,
    }
    if spec.network in ("host", "none"):
        body["netns"] = {"nsmode": spec.network}
    elif spec.network:
        body["netns"] = {"nsmode": "bridge"}
        body["Networks"] = {spec.network: {}}
    return {key: value for key, value in body.items() if value}


def _pruned(reports: object) -> PruneResult:
    """Sum libpod's prune reports, ``[{Id, Err, Size}]``."""
    items = reports if isinstance(reports, list) else []
    removed = [item for item in items if not payload.text(item, "Err")]
    return PruneResult(len(removed), sum(payload.integer(item, "Size") for item in removed))


def _network_body(spec: NetworkSpec) -> dict[str, object]:
    """Map a `NetworkSpec` to libpod's network object."""
    options = dict(spec.options)
    if spec.mtu:
        options["mtu"] = str(spec.mtu)
    if spec.mode:
        options["mode"] = spec.mode
    subnets = []
    if spec.subnet:
        subnet: dict[str, object] = {"subnet": spec.subnet}
        if spec.gateway:
            subnet["gateway"] = spec.gateway
        if spec.ip_range:
            block = ipaddress.ip_network(spec.ip_range)
            subnet["lease_range"] = {"start_ip": str(block[0]), "end_ip": str(block[-1])}
        subnets.append(subnet)
    body: dict[str, object] = {
        "name": spec.name,
        "driver": spec.driver,
        "network_interface": spec.parent,
        "subnets": subnets,
        "internal": spec.internal,
        "ipv6_enabled": spec.ipv6,
        "dns_enabled": spec.driver == "bridge",
        "labels": dict(spec.labels),
        "options": options,
        "ipam_options": {"driver": spec.ipam_driver} if spec.ipam_driver else {},
    }
    return {key: value for key, value in body.items() if value}
