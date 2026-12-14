"""Create, delete, prune, export, import and copy volumes."""

from __future__ import annotations

import os
import tempfile
import weakref
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from docker_ui.connection.service import ConnectionService
from docker_ui.runtime.base import (
    ContainerRuntimeError,
    InUseError,
    NotFoundError,
    PruneResult,
    VolumeDetail,
    VolumeSummary,
    VolumeUsage,
)
from docker_ui.volume.model import check_name


@dataclass(frozen=True)
class VolumeView:
    """What the details dialog shows."""

    detail: VolumeDetail
    usage: VolumeUsage
    users: tuple[str, ...]


class VolumeService:
    """Volume operations on a connected runtime. Every method blocks."""

    def __init__(self, connections: ConnectionService) -> None:
        """Use the sessions of `connections`."""
        self._connections = connections

    def list(self, connection_id: str) -> tuple[VolumeSummary, ...]:
        """Return the volumes."""
        return self._connections.require_runtime(connection_id).list_volumes()

    def view(self, connection_id: str, name: str) -> VolumeView:
        """Return a volume with its usage and users."""
        runtime = self._connections.require_runtime(connection_id)
        return VolumeView(
            runtime.inspect_volume(name), runtime.volume_usage(name), runtime.volume_users(name)
        )

    def create(
        self,
        connection_id: str,
        name: str,
        driver: str = "local",
        options: tuple[tuple[str, str], ...] = (),
        labels: tuple[tuple[str, str], ...] = (),
    ) -> str:
        """Create a volume and return its name.

        Raises:
            ValueError: the name is invalid.
        """
        name = check_name(name, optional=True)
        with self._connections.operation(
            connection_id, "create", "volume", name or "(unnamed)"
        ) as runtime:
            return runtime.create_volume(name, driver.strip() or "local", options, labels)

    def delete(self, connection_id: str, names: Sequence[str]) -> None:
        """Delete volumes; nothing is deleted if one of them is in use.

        Raises:
            InUseError: a container references one of the volumes.
        """
        runtime = self._connections.require_runtime(connection_id)
        for name in names:
            users = runtime.volume_users(name)
            if users:
                raise InUseError(f"{name} is used by {', '.join(users)}")
        for name in names:
            with self._connections.operation(connection_id, "delete", "volume", name) as session:
                session.remove_volume(name)

    def prune(self, connection_id: str) -> PruneResult:
        """Delete every unused volume."""
        with self._connections.operation(connection_id, "prune", "volumes", "unused") as runtime:
            return runtime.prune_volumes()

    def export(self, connection_id: str, name: str, path: Path) -> None:
        """Write the volume to a tar file, readable by its owner only.

        The file appears only when the export is complete.
        """
        with self._connections.operation(connection_id, "export", "volume", name) as runtime:
            descriptor, temporary = tempfile.mkstemp(dir=path.parent, suffix=".partial")
            os.close(descriptor)
            partial = Path(temporary)
            # Removed even if the application quits in the middle.
            cleanup = weakref.finalize(self, partial.unlink, missing_ok=True)
            try:
                runtime.export_volume(name, partial)
                os.replace(partial, path)
            finally:
                cleanup()

    def import_(self, connection_id: str, name: str, path: Path) -> None:
        """Merge a tar file into an existing volume.

        Raises:
            ContainerRuntimeError: the file cannot be read.
        """
        if not path.is_file():
            raise ContainerRuntimeError(f"{path} is not a file")
        with self._connections.operation(connection_id, "import", "volume", name) as runtime:
            runtime.import_volume(name, path)

    def copy(self, source_id: str, name: str, target_id: str, target_name: str) -> None:
        """Copy a volume to another connection through this computer.

        The target volume is created when it does not exist; otherwise the
        files are merged into it.
        """
        target_name = check_name(target_name)
        if source_id == target_id and name == target_name:
            raise ValueError("Choose another target or name")
        source = self._connections.require_runtime(source_id)
        with (
            self._connections.operation(target_id, "copy", "volume", target_name) as target,
            tempfile.TemporaryDirectory(prefix="docker-ui-") as directory,
        ):
            archive = Path(directory) / "volume.tar"
            source.export_volume(name, archive)
            try:
                target.inspect_volume(target_name)
            except NotFoundError:
                target.create_volume(target_name, "local", (), ())
            target.import_volume(target_name, archive)
