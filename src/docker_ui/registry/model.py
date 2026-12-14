"""A registry profile. The password or token is stored elsewhere."""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field

DOCKER_HUB = "docker.io"
_HUB_ALIASES = ("index.docker.io", "registry-1.docker.io", "registry.hub.docker.com")
_ADDRESS = re.compile(r"^[A-Za-z0-9.\-]+(:\d{1,5})?$|^\[[0-9A-Fa-f:]+\](:\d{1,5})?$")


def normalize_address(address: str) -> str:
    """Return ``host[:port]``, dropping a scheme and naming Docker Hub one way.

    Raises:
        ValueError: the text is not a registry host.
    """
    text = address.strip()
    text = re.sub(r"^https?://", "", text, flags=re.IGNORECASE).rstrip("/")
    text = text.removesuffix("/v1").removesuffix("/v2").lower()
    if text in _HUB_ALIASES:
        return DOCKER_HUB
    if not _ADDRESS.match(text):
        raise ValueError("Enter the registry as host or host:port")
    return text


@dataclass(frozen=True)
class Registry:
    """One registry configured on one connection."""

    connection_id: str
    name: str
    address: str
    username: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self) -> None:
        """Normalize the address and require a name."""
        object.__setattr__(self, "address", normalize_address(self.address))
        if not self.name.strip():
            raise ValueError("Enter a name for the registry")

    def to_dict(self) -> dict[str, object]:
        """Return the JSON form."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> Registry:
        """Read the JSON form.

        Raises:
            ValueError: a field is missing or invalid.
        """
        values = {
            key: data.get(key) for key in ("connection_id", "name", "address", "username", "id")
        }
        if not all(isinstance(value, str) for value in values.values()):
            raise ValueError("Incomplete registry entry")
        return cls(**{key: str(value) for key, value in values.items()})
