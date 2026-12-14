"""Parsing of ``volume inspect``, which Docker and libpod answer alike."""

from __future__ import annotations

from collections.abc import Mapping

from docker_ui.runtime import payload
from docker_ui.runtime.base import VolumeDetail


def pairs(data: Mapping[str, object], key: str) -> tuple[tuple[str, str], ...]:
    """Return a string map as sorted pairs."""
    return tuple(sorted((str(k), str(v)) for k, v in payload.mapping(data, key).items()))


def volume_detail(data: Mapping[str, object]) -> VolumeDetail:
    """Build a `VolumeDetail` from an inspect answer."""
    return VolumeDetail(
        name=payload.text(data, "Name"),
        driver=payload.text(data, "Driver"),
        mountpoint=payload.text(data, "Mountpoint"),
        created=payload.timestamp(data.get("CreatedAt")),
        scope=payload.text(data, "Scope"),
        labels=pairs(data, "Labels"),
        options=pairs(data, "Options"),
    )
