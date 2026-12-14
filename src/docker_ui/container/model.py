"""Compose grouping, the texts of the create dialog and IO rates."""

from __future__ import annotations

import shlex
from collections.abc import Sequence
from dataclasses import dataclass

from docker_ui.runtime.base import ContainerStats, ContainerSummary, MountSpec, PortMapping

_PROTOCOLS = ("tcp", "udp", "sctp")
_MAX_PORT = 65535
RESTART_POLICIES = ("no", "always", "unless-stopped", "on-failure")


@dataclass(frozen=True)
class ComposeGroup:
    """The containers of one compose project."""

    project: str
    containers: tuple[ContainerSummary, ...]

    @property
    def running(self) -> int:
        """Return how many containers are running."""
        return sum(1 for item in self.containers if item.state == "running")


def group_by_project(
    containers: Sequence[ContainerSummary],
) -> tuple[tuple[ComposeGroup, ...], tuple[ContainerSummary, ...]]:
    """Split containers into compose projects and the ones without a project."""
    groups: dict[str, list[ContainerSummary]] = {}
    single = []
    for item in containers:
        if item.compose_project:
            groups.setdefault(item.compose_project, []).append(item)
        else:
            single.append(item)
    return (
        tuple(ComposeGroup(name, tuple(items)) for name, items in sorted(groups.items())),
        tuple(single),
    )


def _port_number(text: str) -> int:
    if not text.isdigit() or not 0 < int(text) <= _MAX_PORT:
        raise ValueError(f"“{text}” is not a port number")
    return int(text)


def parse_port(text: str) -> PortMapping:
    """Read ``[[host-ip:]host-port:]container-port[/protocol]``.

    Raises:
        ValueError: the text does not follow that form.
    """
    body, slash, protocol = text.strip().partition("/")
    protocol = protocol.lower() if slash else "tcp"
    if protocol not in _PROTOCOLS:
        raise ValueError(f"“{protocol}” is not tcp, udp or sctp")
    host_ip = ""
    if body.startswith("["):
        host_ip, _, body = body[1:].partition("]:")
    parts = body.split(":")
    if len(parts) == 3 and not host_ip:
        host_ip, parts = parts[0], parts[1:]
    if len(parts) > 2:
        raise ValueError(f"Write a port as 8080:80/tcp, not “{text}”")
    host_port = _port_number(parts[0]) if len(parts) == 2 and parts[0] else None
    return PortMapping(_port_number(parts[-1]), protocol, host_port, host_ip)


def format_port(port: PortMapping) -> str:
    """Return the text form that `parse_port` reads."""
    address = f"[{port.host_ip}]" if ":" in port.host_ip else port.host_ip
    prefix = f"{address}:" if address else ""
    if port.host_port is not None or address:
        prefix += f"{port.host_port or ''}:"
    return f"{prefix}{port.container_port}/{port.protocol}"


def parse_mount(text: str) -> MountSpec:
    """Read ``volume-or-host-path:/container/path[:ro]``.

    Raises:
        ValueError: the text does not follow that form.
    """
    parts = text.strip().split(":")
    mode = parts.pop() if len(parts) == 3 else "rw"
    if len(parts) != 2 or mode not in ("ro", "rw") or not parts[0]:
        raise ValueError(f"Write a volume as name:/path or /host:/path:ro, not “{text}”")
    if not parts[1].startswith("/"):
        raise ValueError("The path in the container must be absolute")
    return MountSpec(parts[0], parts[1], mode == "ro")


def format_mount(mount: MountSpec) -> str:
    """Return the text form that `parse_mount` reads."""
    return f"{mount.source}:{mount.target}{':ro' if mount.read_only else ''}"


def parse_env(values: Sequence[str]) -> tuple[str, ...]:
    """Check ``NAME=value`` entries.

    Raises:
        ValueError: an entry has no name; the value is not repeated.
    """
    for item in values:
        name, equals, _ = item.partition("=")
        if not equals or not name or any(char.isspace() for char in name):
            raise ValueError("Write each variable as NAME=value")
    return tuple(values)


def parse_labels(text: str) -> tuple[tuple[str, str], ...]:
    """Read space-separated ``key=value`` pairs, with shell quoting.

    Raises:
        ValueError: a pair is malformed.
    """
    labels = []
    for item in shlex.split(text):
        key, equals, value = item.partition("=")
        if not equals or not key:
            raise ValueError("Write each label as key=value")
        labels.append((key, value))
    return tuple(labels)


@dataclass(frozen=True)
class StatsRates:
    """One point of the statistics charts; rates are bytes per second."""

    cpu_percent: float | None
    memory_used: int
    network_received: float | None
    network_sent: float | None
    block_read: float | None
    block_written: float | None


class RateTracker:
    """Turn the cumulative IO counters of successive samples into rates."""

    def __init__(self) -> None:
        """Start without a previous sample."""
        self._previous: tuple[float, ContainerStats] | None = None

    def update(self, stats: ContainerStats, moment: float) -> StatsRates:
        """Add a sample taken at `moment` (seconds); the first has no rates."""
        previous, self._previous = self._previous, (moment, stats)

        def rate(name: str) -> float | None:
            if previous is None or moment <= previous[0]:
                return None
            delta: int = getattr(stats, name) - getattr(previous[1], name)
            return max(delta, 0) / (moment - previous[0])

        return StatsRates(
            stats.cpu_percent,
            stats.memory_used,
            rate("network_received"),
            rate("network_sent"),
            rate("block_read"),
            rate("block_written"),
        )
