"""Read disk usage and events, and delete unused data."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

from docker_ui.connection.service import ConnectionService
from docker_ui.network.service import NetworkService
from docker_ui.runtime.base import (
    ContainerRuntime,
    ContainerRuntimeError,
    DiskUsage,
    EventStream,
    PruneResult,
    RuntimeInfo,
)
from docker_ui.system.model import PruneGroup
from docker_ui.volume.service import VolumeService


@dataclass(frozen=True)
class Overview:
    """Storage used by the daemon and the capacity it sits on."""

    usage: DiskUsage
    info: RuntimeInfo


class SystemService:
    """Daemon-wide operations. Every method blocks."""

    def __init__(
        self, connections: ConnectionService, networks: NetworkService, volumes: VolumeService
    ) -> None:
        """Networks and volumes are pruned with their own rules."""
        self._connections = connections
        self._networks = networks
        self._volumes = volumes

    def overview(self, connection_id: str) -> Overview:
        """Return ``system df`` and ``info``. Can be slow."""
        runtime = self._connections.require_runtime(connection_id)
        return Overview(runtime.disk_usage(), runtime.info())

    def events(self, connection_id: str) -> EventStream:
        """Open the live event stream."""
        return self._connections.require_runtime(connection_id).events()

    def prune(self, connection_id: str, groups: Collection[PruneGroup]) -> PruneResult:
        """Delete the unused objects of the chosen groups and add up the result.

        Raises:
            ContainerRuntimeError: some group failed; the others were still tried.
        """
        removed = reclaimed = 0
        failures = []
        for group in PruneGroup:
            if group not in groups:
                continue
            try:
                result = self._prune_group(connection_id, group)
            except ContainerRuntimeError as error:
                failures.append(f"{group.value}: {error}")
            else:
                removed += result.removed
                reclaimed += result.reclaimed
        if failures:
            raise ContainerRuntimeError("; ".join(failures))
        return PruneResult(removed, reclaimed)

    def _prune_group(self, connection_id: str, group: PruneGroup) -> PruneResult:
        if group is PruneGroup.NETWORKS:
            return self._networks.prune(connection_id)
        if group is PruneGroup.VOLUMES:
            return self._volumes.prune(connection_id)
        with self._connections.operation(connection_id, "prune", group.value, "unused") as runtime:
            return _prune(runtime, group)


def _prune(runtime: ContainerRuntime, group: PruneGroup) -> PruneResult:
    if group is PruneGroup.CONTAINERS:
        return runtime.prune_containers()
    if group is PruneGroup.IMAGES:
        return runtime.prune_images()
    return runtime.prune_build_cache()
