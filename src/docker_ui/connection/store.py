"""Persist connection profiles as JSON."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path

from docker_ui.connection.model import Connection
from docker_ui.storage import get_config_dir, read_json_object, write_json_object

_LOGGER = logging.getLogger(__name__)


class ConnectionStore:
    """The saved profiles, in the order the user added them.

    It also remembers the endpoints of deleted profiles, so that runtime
    detection does not recreate a profile the user removed.
    """

    def __init__(self, path: Path | None = None) -> None:
        """Load the profiles from `path` or the default location."""
        self._path = path if path is not None else get_config_dir() / "connections.json"
        data = read_json_object(self._path)
        self._connections: dict[str, Connection] = {}
        items = data.get("connections")
        for item in items if isinstance(items, list) else []:
            try:
                if not isinstance(item, Mapping):
                    raise ValueError("not an object")
                connection = Connection.from_dict(item)
            except ValueError as error:
                _LOGGER.error("Skipping an invalid connection profile: %s", error)
                continue
            self._connections[connection.id] = connection
        dismissed = data.get("dismissed")
        self._dismissed = (
            {url for url in dismissed if isinstance(url, str)}
            if isinstance(dismissed, list)
            else set()
        )

    def all(self) -> tuple[Connection, ...]:
        """Return every profile."""
        return tuple(self._connections.values())

    def get(self, connection_id: str) -> Connection:
        """Return one profile.

        Raises:
            KeyError: there is no profile with this id.
        """
        return self._connections[connection_id]

    @property
    def dismissed(self) -> frozenset[str]:
        """Return the endpoints of profiles the user deleted."""
        return frozenset(self._dismissed)

    def save(self, connection: Connection) -> None:
        """Add a profile or replace the one with the same id."""
        self._connections[connection.id] = connection
        self._dismissed.discard(connection.endpoint)
        self._write()

    def delete(self, connection_id: str) -> None:
        """Remove a profile and remember its endpoint."""
        connection = self._connections.pop(connection_id)
        self._dismissed.add(connection.endpoint)
        self._write()

    def _write(self) -> None:
        write_json_object(
            self._path,
            {
                "connections": [item.to_dict() for item in self._connections.values()],
                "dismissed": sorted(self._dismissed),
            },
        )
