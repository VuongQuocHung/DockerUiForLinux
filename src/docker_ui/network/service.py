"""Create, delete, prune and attach networks."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from docker_ui.connection.service import ConnectionService
from docker_ui.network.model import allowed_drivers, check_address, check_spec, is_built_in
from docker_ui.runtime.base import (
    ContainerSummary,
    InUseError,
    NetworkDetail,
    NetworkSpec,
    NetworkSummary,
    PruneResult,
    UnsupportedError,
)


@dataclass(frozen=True)
class NetworkView:
    """What the details dialog shows and offers."""

    detail: NetworkDetail
    containers: tuple[ContainerSummary, ...]
    built_in: bool
    dns_editable: bool


class NetworkService:
    """Network operations on a connected runtime. Every method blocks."""

    def __init__(self, connections: ConnectionService) -> None:
        """Use the sessions of `connections`."""
        self._connections = connections

    def list(self, connection_id: str) -> tuple[NetworkSummary, ...]:
        """Return the networks."""
        return self._connections.require_runtime(connection_id).list_networks()

    def is_built_in(self, connection_id: str, name: str) -> bool:
        """Tell whether the engine owns the network."""
        return is_built_in(self._connections.require_runtime(connection_id).kind, name)

    def drivers(self, connection_id: str) -> tuple[str, ...]:
        """Return the drivers offered for a new network."""
        runtime = self._connections.require_runtime(connection_id)
        mode = self._connections.get(connection_id).mode
        return allowed_drivers(runtime.network_drivers(), runtime.kind, mode)

    def view(self, connection_id: str, name: str) -> NetworkView:
        """Return a network with its containers."""
        runtime = self._connections.require_runtime(connection_id)
        built_in = is_built_in(runtime.kind, name)
        return NetworkView(
            runtime.inspect_network(name),
            runtime.network_containers(name),
            built_in,
            not built_in and runtime.supports_dns_update(),
        )

    def create(self, connection_id: str, spec: NetworkSpec) -> None:
        """Create a network.

        Raises:
            ValueError: the fields are inconsistent.
        """
        check_spec(spec)
        with self._connections.operation(connection_id, "create", "network", spec.name) as runtime:
            runtime.create_network(spec)

    def delete(self, connection_id: str, names: Sequence[str]) -> None:
        """Delete networks; nothing is deleted if one may not be.

        Raises:
            InUseError: a network is built in or has containers, stopped or not.
        """
        runtime = self._connections.require_runtime(connection_id)
        for name in names:
            if is_built_in(runtime.kind, name):
                raise InUseError(f"{name} is a built-in network")
            containers = runtime.network_containers(name)
            if containers:
                users = ", ".join(item.name for item in containers)
                raise InUseError(f"{name} is used by {users}")
        for name in names:
            with self._connections.operation(connection_id, "delete", "network", name) as session:
                session.remove_network(name)

    def prune(self, connection_id: str) -> PruneResult:
        """Delete every user network without containers.

        The engines' own prune treats a network with only stopped containers
        as unused, so the networks are checked and removed one by one.
        """
        runtime = self._connections.require_runtime(connection_id)
        unused = [
            network.name
            for network in runtime.list_networks()
            if not is_built_in(runtime.kind, network.name)
            and not runtime.network_containers(network.name)
        ]
        with self._connections.operation(connection_id, "prune", "networks", "unused") as session:
            for name in unused:
                session.remove_network(name)
        return PruneResult(len(unused), 0)

    def connect(
        self,
        connection_id: str,
        network: str,
        container: ContainerSummary,
        address: str = "",
        aliases: tuple[str, ...] = (),
    ) -> None:
        """Attach a container.

        Raises:
            ValueError: the address is invalid.
        """
        address = check_address(address) if address.strip() else ""
        with self._connections.operation(
            connection_id, "connect", "container", f"{container.name} to {network}"
        ) as runtime:
            runtime.connect_network(network, container.id, address, aliases)

    def disconnect(self, connection_id: str, network: str, container: ContainerSummary) -> None:
        """Detach a container."""
        with self._connections.operation(
            connection_id, "disconnect", "container", f"{container.name} from {network}"
        ) as runtime:
            runtime.disconnect_network(network, container.id)

    def update_dns(self, connection_id: str, name: str, servers: Sequence[str]) -> None:
        """Make `servers` the network's DNS servers.

        Raises:
            ValueError: an entry is not an IP address.
            UnsupportedError: the engine cannot change this network.
        """
        wanted = [check_address(server) for server in servers]
        view = self.view(connection_id, name)
        if not view.dns_editable:
            raise UnsupportedError("The DNS servers of this network cannot be changed")
        current = view.detail.dns_servers
        add = tuple(server for server in wanted if server not in current)
        remove = tuple(server for server in current if server not in wanted)
        if not add and not remove:
            return
        with self._connections.operation(connection_id, "update", "network", name) as runtime:
            runtime.update_network_dns(name, add, remove)
