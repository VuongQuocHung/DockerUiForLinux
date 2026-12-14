"""Parsing of ``container inspect`` and the terminal stream, shared by both engines."""

from __future__ import annotations

import re
import socket
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress

from docker_ui.runtime import payload
from docker_ui.runtime.base import (
    ContainerDetail,
    ContainerSpec,
    MountSpec,
    NetworkAttachment,
    PortMapping,
    TerminalSession,
    compose_project,
)

_ANONYMOUS_VOLUME = re.compile(r"^[0-9a-f]{64}$")
# "pasta" and "slirp4netns" are the default modes of rootless Podman.
_DEFAULT_NETWORKS = ("", "default", "bridge", "podman", "pasta", "slirp4netns")
_NANOSECONDS = 1_000_000_000


def _strings(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,) if value else ()
    if isinstance(value, list):
        return tuple(item for item in value if isinstance(item, str))
    return ()


def _ports(bindings: Mapping[str, object]) -> tuple[PortMapping, ...]:
    ports = []
    for key, hosts in bindings.items():
        number, _, protocol = str(key).partition("/")
        if not number.isdigit():
            continue
        for host in hosts if isinstance(hosts, list) else []:
            published = payload.text(host, "HostPort")
            address = payload.text(host, "HostIp")
            ports.append(
                PortMapping(
                    int(number),
                    protocol or "tcp",
                    int(published) if published.isdigit() else None,
                    "" if address == "0.0.0.0" else address,
                )
            )
    return tuple(sorted(ports, key=lambda p: (p.container_port, p.protocol, p.host_port or 0)))


def _mounts(items: object) -> tuple[MountSpec, ...]:
    mounts = []
    for item in items if isinstance(items, list) else []:
        kind = payload.text(item, "Type")
        source = payload.text(item, "Name" if kind == "volume" else "Source")
        # Anonymous volumes and tmpfs are not carried over to a copy.
        if kind not in ("volume", "bind") or not source or _ANONYMOUS_VOLUME.match(source):
            continue
        read_only = not payload.boolean(item, "RW")
        mounts.append(MountSpec(source, payload.text(item, "Destination"), read_only))
    return tuple(sorted(mounts, key=lambda m: m.target))


def _network(mode: str, attached: Sequence[str]) -> str:
    """Return the network a copy should join, "" for the engine's default."""
    if ":" in mode:  # another container's or a namespace path
        return ""
    if mode not in _DEFAULT_NETWORKS:
        return mode
    # Podman reports "bridge" for a container on a named network.
    if any(name in _DEFAULT_NETWORKS for name in attached):
        return ""
    return next(iter(attached), "")


def _environment(data: Mapping[str, object]) -> tuple[str, ...]:
    """Return the variables without the host name Podman adds on start."""
    variables = _strings(payload.mapping(data, "Config").get("Env"))
    hostname = payload.text(data, "Config", "Hostname")
    if not hostname or not payload.text(data, "Id").startswith(hostname):
        return variables
    return tuple(item for item in variables if item != f"HOSTNAME={hostname}")


def container_detail(data: Mapping[str, object]) -> ContainerDetail:
    """Build a `ContainerDetail` from an inspect answer."""
    config = payload.mapping(data, "Config")
    host = payload.mapping(data, "HostConfig")
    state = payload.mapping(data, "State")
    labels = payload.mapping(config, "Labels")
    mode = payload.text(host, "NetworkMode")
    networks = tuple(
        NetworkAttachment(
            name,
            payload.text(settings, "IPAddress"),
            _strings(payload.sequence(settings, "Aliases")),
        )
        for name, settings in payload.mapping(data, "NetworkSettings", "Networks").items()
    )
    restart = payload.text(host, "RestartPolicy", "Name")
    nano = payload.integer(host, "NanoCpus")
    period = payload.integer(host, "CpuPeriod")
    cpus = nano / _NANOSECONDS if nano else 0.0
    if not cpus and period:
        cpus = max(payload.integer(host, "CpuQuota"), 0) / period
    spec = ContainerSpec(
        image=payload.text(data, "ImageName") or payload.text(config, "Image"),
        name=payload.text(data, "Name").lstrip("/"),
        env=_environment(data),
        ports=_ports(payload.mapping(host, "PortBindings")),
        mounts=_mounts(data.get("Mounts")),
        network=_network(mode, [item.name for item in networks]),
        command=_strings(config.get("Cmd")),
        entrypoint=_strings(config.get("Entrypoint")),
        user=payload.text(config, "User"),
        working_dir=payload.text(config, "WorkingDir"),
        labels=tuple(sorted((str(k), str(v)) for k, v in labels.items())),
        restart_policy="" if restart == "no" else restart,
        privileged=payload.boolean(host, "Privileged"),
        tty=payload.boolean(config, "Tty"),
        stdin_open=payload.boolean(config, "OpenStdin"),
        memory=payload.integer(host, "Memory"),
        cpus=cpus,
    )
    return ContainerDetail(
        id=payload.text(data, "Id"),
        name=spec.name,
        image_id=payload.text(data, "Image"),
        state=payload.text(state, "Status"),
        health=payload.text(state, "Health", "Status"),
        exit_code=payload.integer(state, "ExitCode"),
        created=payload.timestamp(data.get("Created")),
        started=payload.timestamp(state.get("StartedAt")),
        compose_project=compose_project(labels),
        networks=networks,
        spec=spec,
    )


class SocketTerminal(TerminalSession):
    """A `TerminalSession` over the raw connection of an ``exec`` request."""

    def __init__(
        self,
        read: Callable[[], bytes],
        connection: socket.socket,
        resize: Callable[[int, int], None],
        release: Callable[[], None],
    ) -> None:
        """Wrap the stream.

        Args:
            read: returns the next chunk of output, empty at the end.
            connection: the socket underneath, used to write and to stop.
            resize: asks the daemon to resize the pseudo-terminal.
            release: frees the HTTP response.
        """
        self._read = read
        self._connection = connection
        self._resize = resize
        self._release = release
        self._closed = False

    def read(self) -> bytes:
        """Block for output; empty bytes mean the process has ended."""
        try:
            return b"" if self._closed else self._read()
        except (OSError, ValueError, AttributeError):
            # Closing the session makes the pending read fail.
            return b""

    def write(self, data: bytes) -> None:
        """Send keyboard input; ignored once the session is over."""
        if not self._closed:
            with suppress(OSError):
                self._connection.sendall(data)

    def resize(self, rows: int, columns: int) -> None:
        """Tell the process the size of the terminal."""
        if not self._closed and rows > 0 and columns > 0:
            self._resize(rows, columns)

    def close(self) -> None:
        """End the session."""
        if self._closed:
            return
        self._closed = True
        with suppress(OSError):
            self._connection.shutdown(socket.SHUT_RDWR)
        self._release()
