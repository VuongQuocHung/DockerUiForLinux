"""Where registry passwords and tokens live: the desktop keyring.

See https://gnome.pages.gitlab.gnome.org/libsecret/.
"""

from __future__ import annotations

from typing import Any, Protocol

_SCHEMA = "io.github.vuongquochung.DockerUi.Registry"


class SecretError(Exception):
    """The keyring could not be used."""


class SecretStore(Protocol):
    """Keeps one secret per registry ID."""

    def get(self, key: str) -> str | None:
        """Return the secret, or None."""

    def set(self, key: str, secret: str, label: str) -> None:
        """Store or replace the secret."""

    def delete(self, key: str) -> None:
        """Forget the secret."""


class KeyringSecretStore:
    """`SecretStore` backed by libsecret.

    ``gi`` is imported on first use so tests and CI do not need it.
    """

    def get(self, key: str) -> str | None:
        """Return the secret, or None."""
        secret, schema, glib = self._load()
        try:
            value = secret.password_lookup_sync(schema, {"registry": key}, None)
        except glib.Error as error:
            raise SecretError(f"Could not read the keyring: {error.message}") from error
        return None if value is None else str(value)

    def set(self, key: str, secret: str, label: str) -> None:
        """Store or replace the secret."""
        api, schema, glib = self._load()
        try:
            api.password_store_sync(
                schema, {"registry": key}, api.COLLECTION_DEFAULT, label, secret, None
            )
        except glib.Error as error:
            raise SecretError(f"Could not write the keyring: {error.message}") from error

    def delete(self, key: str) -> None:
        """Forget the secret."""
        secret, schema, glib = self._load()
        try:
            secret.password_clear_sync(schema, {"registry": key}, None)
        except glib.Error as error:
            raise SecretError(f"Could not write the keyring: {error.message}") from error

    @staticmethod
    def _load() -> tuple[Any, Any, Any]:
        try:
            import gi  # pylint: disable=import-outside-toplevel

            gi.require_version("Secret", "1")
            from gi.repository import GLib, Secret  # pylint: disable=import-outside-toplevel
        except (ImportError, ValueError) as error:
            raise SecretError("libsecret is not installed") from error
        schema = Secret.Schema.new(
            _SCHEMA, Secret.SchemaFlags.NONE, {"registry": Secret.SchemaAttributeType.STRING}
        )
        return Secret, schema, GLib
