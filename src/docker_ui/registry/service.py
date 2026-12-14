"""Add, edit and delete the registries of a connection."""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path

from docker_ui.registry.model import Registry, normalize_address
from docker_ui.registry.secrets import SecretStore
from docker_ui.runtime.base import NotFoundError, RegistryAuth
from docker_ui.storage import get_config_dir, read_json_object, write_json_object

_LOGGER = logging.getLogger(__name__)


class RegistryService:
    """Registry profiles in ``registries.json``, their secrets in a `SecretStore`."""

    def __init__(self, secrets: SecretStore, path: Path | None = None) -> None:
        """Use `path`, by default in the user's config directory."""
        self._secrets = secrets
        self._path = path or get_config_dir() / "registries.json"

    def for_connection(self, connection_id: str) -> tuple[Registry, ...]:
        """Return the registries of one connection."""
        return tuple(item for item in self._all() if item.connection_id == connection_id)

    def get(self, registry_id: str) -> Registry:
        """Return one registry.

        Raises:
            NotFoundError: there is no such registry.
        """
        for item in self._all():
            if item.id == registry_id:
                return item
        raise NotFoundError("The registry no longer exists")

    def add(
        self, connection_id: str, name: str, address: str, username: str, password: str
    ) -> Registry:
        """Save a new registry.

        Raises:
            ValueError: a field is invalid or the address is already configured.
            SecretError: the password could not be stored.
        """
        registry = Registry(connection_id, name.strip(), address, username.strip())
        self._check_unique(registry)
        if registry.username:
            if not password:
                raise ValueError("Enter the password or token for this user")
            self._secrets.set(registry.id, password, f"Docker UI: {registry.name}")
        self._save([*self._all(), registry])
        _log("added", registry)
        return registry

    def update(
        self, registry_id: str, name: str, address: str, username: str, password: str = ""
    ) -> Registry:
        """Change a registry; an empty `password` keeps the stored one.

        Raises:
            ValueError: a field is invalid or the address is already configured.
            SecretError: the keyring could not be used.
        """
        current = self.get(registry_id)
        registry = replace(current, name=name.strip(), address=address, username=username.strip())
        self._check_unique(registry)
        if not registry.username:
            if current.username:
                self._secrets.delete(registry_id)
        elif password:
            self._secrets.set(registry_id, password, f"Docker UI: {registry.name}")
        elif not current.username:
            raise ValueError("Enter the password or token for this user")
        self._save([registry if item.id == registry_id else item for item in self._all()])
        _log("edited", registry)
        return registry

    def delete(self, registry_id: str) -> None:
        """Remove a registry and its secret."""
        registry = self.get(registry_id)
        if registry.username:
            self._secrets.delete(registry_id)
        self._save([item for item in self._all() if item.id != registry_id])
        _log("deleted", registry)

    def forget_connection(self, connection_id: str) -> None:
        """Delete the registries of a deleted connection."""
        for registry in self.for_connection(connection_id):
            self.delete(registry.id)

    def find(self, connection_id: str, address: str) -> Registry | None:
        """Return the registry configured for `address`, if any."""
        wanted = normalize_address(address)
        return next((r for r in self.for_connection(connection_id) if r.address == wanted), None)

    def auth_for(self, registry: Registry) -> RegistryAuth | None:
        """Return the credentials of `registry`, or None for anonymous access.

        Raises:
            SecretError: the keyring could not be read.
        """
        if not registry.username:
            return None
        password = self._secrets.get(registry.id)
        return None if password is None else RegistryAuth(registry.username, password)

    def _check_unique(self, registry: Registry) -> None:
        for other in self.for_connection(registry.connection_id):
            if other.id != registry.id and other.address == registry.address:
                raise ValueError(f"{registry.address} is already configured as “{other.name}”")

    def _all(self) -> list[Registry]:
        items = read_json_object(self._path).get("registries")
        registries = []
        for item in items if isinstance(items, list) else []:
            try:
                registries.append(Registry.from_dict(item))
            except (ValueError, AttributeError):
                _LOGGER.error("Ignoring an invalid entry in %s", self._path)
        return registries

    def _save(self, registries: list[Registry]) -> None:
        write_json_object(self._path, {"registries": [item.to_dict() for item in registries]})


def _log(action: str, registry: Registry) -> None:
    _LOGGER.info(
        "Registry %s: name=%r address=%s connection=%s",
        action,
        registry.name,
        registry.address,
        registry.connection_id,
    )
