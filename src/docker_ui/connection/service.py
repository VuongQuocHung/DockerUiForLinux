"""Business rules of connections: profiles, sessions and runtime control."""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Protocol
from urllib.parse import urlsplit

from docker_ui.connection.model import Connection
from docker_ui.connection.store import ConnectionStore
from docker_ui.runtime.base import (
    ContainerRuntime,
    ContainerRuntimeError,
    NotFoundError,
    RuntimeInfo,
    RuntimeKind,
    RuntimeMode,
    RuntimeUnavailableError,
)
from docker_ui.runtime.detect import DetectedRuntime, detect_runtimes
from docker_ui.runtime.factory import connect as open_runtime

_LOGGER = logging.getLogger(__name__)

# Units to start, and to stop. Stopping only docker.service would leave
# docker.socket active, which restarts the daemon on the next request.
_START_UNITS = {RuntimeKind.DOCKER: "docker.service", RuntimeKind.PODMAN: "podman.socket"}
_STOP_UNITS = {
    RuntimeKind.DOCKER: ("docker.socket", "docker.service"),
    RuntimeKind.PODMAN: ("podman.socket", "podman.service"),
}
_START_WAIT_SECONDS = 15.0


class UnitController(Protocol):
    """Starts and stops systemd units."""

    def start(self, unit: str, user: bool) -> None:
        """Start a unit on the user or system manager."""

    def stop(self, unit: str, user: bool) -> None:
        """Stop a unit on the user or system manager."""


def describe(connection: Connection) -> str:
    """Return the connection's identification for log lines (no secrets)."""
    return (
        f"id={connection.id} name={connection.display_name!r} "
        f"runtime={connection.runtime.value} mode={connection.mode.value} "
        f"endpoint={connection.endpoint}"
    )


def _socket_state(connection: Connection) -> tuple[int, int] | None:
    """Identify the local socket file, None when there is none."""
    parts = urlsplit(connection.endpoint)
    if parts.scheme != "unix":
        return None
    try:
        status = os.stat(parts.path)
    except OSError:
        return None
    return status.st_ino, status.st_ctime_ns


def _socket_missing(connection: Connection) -> bool:
    """Tell whether a local socket is certainly absent, not merely forbidden."""
    parts = urlsplit(connection.endpoint)
    if parts.scheme != "unix":
        return False
    try:
        os.stat(parts.path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


class ConnectionService:
    """Manage profiles and the live runtime session of each.

    `connect`, `start_runtime`, `stop_runtime` and `info` block, so call them
    from worker threads. Sessions are guarded by a lock for that reason.
    """

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        store: ConnectionStore,
        units: UnitController,
        connector: Callable[..., ContainerRuntime] = open_runtime,
        detector: Callable[[], tuple[DetectedRuntime, ...]] = detect_runtimes,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Wire the service to its storage and its collaborators."""
        self._store = store
        self._units = units
        self._connector = connector
        self._detector = detector
        self._sleep = sleep
        self._sessions: dict[str, ContainerRuntime] = {}
        self._lock = threading.Lock()
        # Profiles that failed or that the user disconnected, with the socket
        # seen then: they are not autoconnected until that socket is replaced.
        self._held: dict[str, tuple[int, int] | None] = {}

    def switch_to(self, connection_id: str) -> None:
        """Record that the user switched to another connection."""
        _LOGGER.info("Switched connection: %s", describe(self.get(connection_id)))

    def connections(self) -> tuple[Connection, ...]:
        """Return all profiles."""
        return self._store.all()

    def get(self, connection_id: str) -> Connection:
        """Return one profile.

        Raises:
            NotFoundError: there is no such profile.
        """
        try:
            return self._store.get(connection_id)
        except KeyError:
            raise NotFoundError("The connection no longer exists") from None

    def add(self, connection: Connection) -> None:
        """Save a new profile."""
        self._store.save(connection)
        _LOGGER.info("Connection added: %s", describe(connection))

    def update(self, connection: Connection) -> None:
        """Save changes; a session opened with old settings is closed."""
        previous = self.get(connection.id)
        self._store.save(connection)
        if previous.to_endpoint() != connection.to_endpoint() or not connection.enabled:
            self._close_session(connection.id)
            self._held.pop(connection.id, None)
        _LOGGER.info("Connection edited: %s", describe(connection))

    def delete(self, connection_id: str) -> None:
        """Close and remove a profile."""
        connection = self.get(connection_id)
        self._close_session(connection_id)
        self._held.pop(connection_id, None)
        self._store.delete(connection_id)
        _LOGGER.info("Connection deleted: %s", describe(connection))

    def set_enabled(self, connection_id: str, enabled: bool) -> None:
        """Turn a profile on or off; a disabled one is disconnected."""
        connection = replace(self.get(connection_id), enabled=enabled)
        self._store.save(connection)
        if not enabled:
            self._close_session(connection_id)
        self._held.pop(connection_id, None)
        _LOGGER.info(
            "Connection %s: %s", "enabled" if enabled else "disabled", describe(connection)
        )

    def discover(self) -> tuple[Connection, ...]:
        """Add a profile for each local runtime that has none yet.

        Runtimes whose profile the user deleted are left alone.
        """
        known = {item.endpoint for item in self._store.all()} | self._store.dismissed
        added = []
        for found in self._detector():
            if found.url in known:
                continue
            connection = Connection(found.kind, found.mode, found.url, autostart=True)
            self.add(connection)
            added.append(connection)
        return tuple(added)

    def runtime(self, connection_id: str) -> ContainerRuntime | None:
        """Return the live session, if connected."""
        with self._lock:
            return self._sessions.get(connection_id)

    def require_runtime(self, connection_id: str) -> ContainerRuntime:
        """Return the live session.

        Raises:
            RuntimeUnavailableError: the profile is not connected.
        """
        runtime = self.runtime(connection_id)
        if runtime is None:
            raise RuntimeUnavailableError("Not connected")
        return runtime

    def connect(self, connection_id: str) -> ContainerRuntime:
        """Open a session, reusing an existing one.

        Raises:
            ContainerRuntimeError: the daemon cannot be used.
        """
        connection = self.get(connection_id)
        if not connection.enabled:
            raise ContainerRuntimeError("The connection is disabled")
        existing = self.runtime(connection_id)
        if existing is not None:
            return existing
        try:
            runtime = self._connector(connection.to_endpoint())
        except (ContainerRuntimeError, ValueError) as error:
            _LOGGER.warning("Connection failed: %s: %s", describe(connection), error)
            self._held[connection_id] = _socket_state(connection)
            raise
        with self._lock:
            winner = self._sessions.setdefault(connection_id, runtime)
        self._held.pop(connection_id, None)
        if winner is not runtime:
            runtime.close()
        else:
            _LOGGER.info("Connected: %s", describe(connection))
        return winner

    def disconnect(self, connection_id: str) -> None:
        """Close the session because the user asked; it stays closed."""
        self._held[connection_id] = _socket_state(self.get(connection_id))
        self._close_session(connection_id)

    def _close_session(self, connection_id: str) -> None:
        with self._lock:
            runtime = self._sessions.pop(connection_id, None)
        if runtime is not None:
            runtime.close()

    def close(self) -> None:
        """Close every session."""
        for connection in self._store.all():
            self._close_session(connection.id)

    @contextmanager
    def operation(
        self, connection_id: str, action: str, resource: str, name: str
    ) -> Iterator[ContainerRuntime]:
        """Yield the session and log how a change to a resource ended.

        Args:
            connection_id: where the resource lives.
            action: what is done, such as ``"delete"``.
            resource: the kind of resource.
            name: its name or ID. Must not contain secrets.
        """
        connection = self.get(connection_id)
        target = f"{action} {resource} {name!r} on {describe(connection)}"
        try:
            yield self.require_runtime(connection_id)
        except Exception as error:
            _LOGGER.warning("Failed to %s: %s", target, type(error).__name__)
            raise
        _LOGGER.info("Succeeded to %s", target)

    def info(self, connection_id: str) -> RuntimeInfo:
        """Return the connected daemon's ``info``."""
        return self.require_runtime(connection_id).info()

    def ready_to_autoconnect(self) -> tuple[str, ...]:
        """Return profiles that should connect now: a local socket has appeared.

        A held profile is left alone until its socket is replaced, so a
        permission problem is not retried every few seconds and a disconnect is
        not undone.
        """
        ready = []
        for item in self._store.all():
            socket = _socket_state(item)
            if socket is None:
                if item.id in self._held:
                    self._held[item.id] = None
            elif (
                item.enabled
                and item.autoconnect
                and self.runtime(item.id) is None
                and (item.id not in self._held or self._held[item.id] != socket)
            ):
                ready.append(item.id)
        return tuple(ready)

    def autoconnect_at_startup(self) -> tuple[str, ...]:
        """Return the profiles to connect when the application starts.

        A local runtime without a socket is not running; `ready_to_autoconnect`
        picks it up once it is.
        """
        return tuple(
            item.id
            for item in self._store.all()
            if item.enabled and item.autoconnect and not _socket_missing(item)
        )

    def can_control(self, connection: Connection) -> bool:
        """Tell whether the application may start and stop this runtime.

        Only local runtimes known to detection have a systemd unit.
        """
        return connection.autostart and any(
            found.url == connection.endpoint for found in self._detector()
        )

    def start_runtime(self, connection_id: str) -> None:
        """Start the runtime, then connect if the profile asks for it.

        Raises:
            PermissionRequiredError: Polkit permission was not granted.
        """
        connection = self._controllable(connection_id)
        self._units.start(_START_UNITS[connection.runtime], connection.mode is RuntimeMode.ROOTLESS)
        _LOGGER.info("Runtime started: %s", describe(connection))
        if connection.autoconnect and connection.enabled:
            self._connect_when_ready(connection_id)

    def stop_runtime(self, connection_id: str) -> None:
        """Disconnect and stop the runtime.

        Raises:
            PermissionRequiredError: Polkit permission was not granted.
        """
        connection = self._controllable(connection_id)
        user = connection.mode is RuntimeMode.ROOTLESS
        for unit in _STOP_UNITS[connection.runtime]:
            try:
                self._units.stop(unit, user)
            except NotFoundError:
                continue  # rootless Docker, for one, has no socket unit
        self.disconnect(connection_id)
        _LOGGER.info("Runtime stopped: %s", describe(connection))

    def _controllable(self, connection_id: str) -> Connection:
        connection = self.get(connection_id)
        if not self.can_control(connection):
            raise ContainerRuntimeError("This runtime cannot be started or stopped here")
        return connection

    def _connect_when_ready(self, connection_id: str) -> None:
        """Retry while the freshly started daemon creates its socket."""
        deadline = time.monotonic() + _START_WAIT_SECONDS
        while True:
            try:
                self.connect(connection_id)
                return
            except RuntimeUnavailableError:
                if time.monotonic() >= deadline:
                    raise
                self._sleep(0.5)
