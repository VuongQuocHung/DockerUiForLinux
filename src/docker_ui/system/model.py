"""Names of the storage groups, event filtering and what can be pruned."""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum

from docker_ui.runtime.base import Event, UsageKind

GROUP_TITLES = {
    UsageKind.IMAGES: "Images",
    UsageKind.CONTAINERS: "Containers",
    UsageKind.VOLUMES: "Volumes",
    UsageKind.BUILD_CACHE: "Build cache",
}
EVENT_KINDS = ("container", "image", "volume", "network")


class PruneGroup(StrEnum):
    """A category the cleanup dialog offers, in the order it is pruned.

    Containers go first because removing them frees the rest.
    """

    CONTAINERS = "containers"
    NETWORKS = "networks"
    VOLUMES = "volumes"
    IMAGES = "images"
    BUILD_CACHE = "build_cache"


PRUNE_LABELS = {
    PruneGroup.CONTAINERS: ("Stopped containers", ""),
    PruneGroup.NETWORKS: ("Unused networks", ""),
    PruneGroup.VOLUMES: ("Unused volumes", "Volumes hold your data"),
    PruneGroup.IMAGES: ("Unused images", "Every image no container uses, tagged ones too"),
    PruneGroup.BUILD_CACHE: ("Build cache", ""),
}


def prune_choices(has_build_cache: bool) -> tuple[tuple[PruneGroup, bool], ...]:
    """Return each offered group with whether it starts selected."""
    return tuple(
        (group, group is not PruneGroup.VOLUMES)
        for group in PruneGroup
        if has_build_cache or group is not PruneGroup.BUILD_CACHE
    )


def matching(events: Sequence[Event], kind: str) -> list[Event]:
    """Return the events of one resource kind, or all of them for ``""``."""
    return [event for event in events if not kind or event.kind == kind]
