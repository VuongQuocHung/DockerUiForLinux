"""Create, stop, delete and inspect containers."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from docker_ui.connection.service import ConnectionService
from docker_ui.runtime.base import (
    ContainerDetail,
    ContainerRuntime,
    ContainerRuntimeError,
    ContainerSpec,
    ContainerStats,
    ContainerSummary,
    TerminalSession,
)

# Prefer bash and fall back to sh, which almost every image has.
_SHELL = ("/bin/sh", "-c", "command -v bash >/dev/null 2>&1 && exec bash || exec sh")


class ContainerService:
    """Container operations on a connected runtime. Every method blocks."""

    def __init__(self, connections: ConnectionService) -> None:
        """Use the sessions of `connections`."""
        self._connections = connections

    def list(self, connection_id: str) -> tuple[ContainerSummary, ...]:
        """Return all containers."""
        return self._connections.require_runtime(connection_id).list_containers()

    def detail(self, connection_id: str, container_id: str) -> ContainerDetail:
        """Return one container."""
        return self._connections.require_runtime(connection_id).inspect_container(container_id)

    def stats(self, connection_id: str, container_id: str) -> ContainerStats:
        """Return one usage sample."""
        return self._connections.require_runtime(connection_id).container_stats(container_id)

    def terminal(self, connection_id: str, container_id: str) -> TerminalSession:
        """Open a shell in a running container."""
        with self._connections.operation(
            connection_id, "open a terminal in", "container", container_id[:12]
        ) as runtime:
            return runtime.open_terminal(container_id, _SHELL)

    def create(self, connection_id: str, spec: ContainerSpec, start: bool = True) -> str:
        """Create a container and optionally start it; return its ID.

        Raises:
            ContainerRuntimeError: creation or start failed. The message never
                repeats an environment value.
        """
        name = spec.name or spec.image
        try:
            with self._connections.operation(connection_id, "create", "container", name) as runtime:
                identifier = runtime.create_container(spec)
            if start:
                with self._connections.operation(
                    connection_id, "start", "container", name
                ) as runtime:
                    runtime.start_container(identifier)
        except ContainerRuntimeError as error:
            raise type(error)(_redact(str(error), spec.env)) from None
        return identifier

    def stop(self, connection_id: str, containers: Sequence[tuple[str, str]]) -> None:
        """Stop ``(id, name)`` containers; try all and report the failures."""
        self._each(connection_id, "stop", containers, lambda r, i: r.stop_container(i))

    def delete(self, connection_id: str, containers: Sequence[tuple[str, str]]) -> None:
        """Delete ``(id, name)`` containers; try all and report the failures."""
        self._each(connection_id, "delete", containers, lambda r, i: r.remove_container(i))

    def _each(
        self,
        connection_id: str,
        action: str,
        containers: Sequence[tuple[str, str]],
        apply: Callable[[ContainerRuntime, str], None],
    ) -> None:
        failures: list[ContainerRuntimeError] = []
        for identifier, name in containers:
            try:
                with self._connections.operation(
                    connection_id, action, "container", name
                ) as runtime:
                    apply(runtime, identifier)
            except ContainerRuntimeError as error:
                failures.append(error)
        if len(failures) == 1:
            raise failures[0]
        if failures:
            details = "; ".join(str(error) for error in failures)
            raise ContainerRuntimeError(f"{len(failures)} containers failed: {details}")


def _redact(message: str, variables: Sequence[str]) -> str:
    for variable in variables:
        value = variable.partition("=")[2]
        if len(value) > 2:
            message = message.replace(value, "***")
    return message
