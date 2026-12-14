"""The connection profile (see "Connection module" in ``REQUIREMENTS.md``)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from docker_ui.runtime.base import Endpoint, RuntimeKind, RuntimeMode, TlsConfig


def _new_id() -> str:
    return uuid4().hex


@dataclass(frozen=True, slots=True)
class Connection:  # pylint: disable=too-many-instance-attributes
    """One saved profile. Invalid combinations raise ``ValueError``.

    ``autostart`` allows the application to start the runtime; ``autoconnect``
    connects as soon as the runtime is ready.
    """

    runtime: RuntimeKind
    mode: RuntimeMode
    endpoint: str
    id: str = field(default_factory=_new_id)
    name: str = ""
    description: str = ""
    tls: TlsConfig | None = None
    identity: Path | None = None
    autostart: bool = False
    autoconnect: bool = True
    enabled: bool = True

    def __post_init__(self) -> None:
        """Validate the endpoint and the options that depend on its scheme."""
        url = self.to_endpoint().url
        parts = urlsplit(url)
        if parts.scheme == "unix" and not parts.path.startswith("/"):
            raise ValueError("A unix:// endpoint needs an absolute socket path")
        if parts.scheme != "unix" and not parts.netloc:
            raise ValueError("The endpoint needs a host")
        if parts.scheme == "tcp" and parts.port is None:
            raise ValueError("A tcp:// endpoint needs a port")

    def to_endpoint(self) -> Endpoint:
        """Return what the runtime factory needs to connect."""
        return Endpoint(self.runtime, self.endpoint, self.tls, self.identity)

    @property
    def display_name(self) -> str:
        """Return the user's name, or one built from the runtime and endpoint."""
        if self.name.strip():
            return self.name.strip()
        parts = urlsplit(self.endpoint)
        where = parts.path if parts.scheme == "unix" else parts.netloc.rpartition("@")[2]
        return f"{self.runtime.value.title()} @ {where}"

    @property
    def initials(self) -> str:
        """Return the two letters shown on the sidebar button."""
        letters = "".join(char for char in self.display_name if char.isalnum())[:2]
        return letters.capitalize() or "?"

    @property
    def scope(self) -> str:
        """Return "rootless", "rootful" or, for another host, "remote".

        Two local profiles of one engine have the same initials and differ here.
        """
        return self.mode.value if urlsplit(self.endpoint).scheme == "unix" else "remote"

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-serializable form. TLS and SSH keys stay as paths."""
        tls = None
        if self.tls is not None:
            tls = {
                "ca_cert": _path_text(self.tls.ca_cert),
                "client_cert": _path_text(self.tls.client_cert),
                "client_key": _path_text(self.tls.client_key),
                "skip_verify": self.tls.skip_verify,
            }
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "runtime": self.runtime.value,
            "mode": self.mode.value,
            "endpoint": self.endpoint,
            "tls": tls,
            "identity": _path_text(self.identity),
            "autostart": self.autostart,
            "autoconnect": self.autoconnect,
            "enabled": self.enabled,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> Connection:
        """Rebuild a profile.

        Raises:
            ValueError: a required value is missing or invalid.
        """
        tls_data = data.get("tls")
        tls = None
        if isinstance(tls_data, Mapping):
            tls = TlsConfig(
                _path(tls_data.get("ca_cert")),
                _path(tls_data.get("client_cert")),
                _path(tls_data.get("client_key")),
                tls_data.get("skip_verify") is True,
            )
        identifier = data.get("id")
        if not isinstance(identifier, str) or not identifier:
            raise ValueError("The profile has no id")
        return cls(
            runtime=RuntimeKind(str(data.get("runtime"))),
            mode=RuntimeMode(str(data.get("mode"))),
            endpoint=str(data.get("endpoint", "")),
            id=identifier,
            name=str(data.get("name") or ""),
            description=str(data.get("description") or ""),
            tls=tls,
            identity=_path(data.get("identity")),
            autostart=data.get("autostart") is True,
            autoconnect=data.get("autoconnect") is True,
            enabled=data.get("enabled") is not False,
        )


def _path_text(path: Path | None) -> str | None:
    return None if path is None else str(path)


def _path(value: object) -> Path | None:
    return Path(value) if isinstance(value, str) and value else None
