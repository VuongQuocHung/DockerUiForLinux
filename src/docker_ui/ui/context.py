"""What every view needs from the application."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from docker_ui.connection.service import ConnectionService
from docker_ui.container.service import ContainerService
from docker_ui.image.service import ImageService
from docker_ui.network.service import NetworkService
from docker_ui.notifications import Notifier
from docker_ui.registry.service import RegistryService
from docker_ui.runtime.base import PermissionRequiredError
from docker_ui.settings import SettingsStore
from docker_ui.system.service import SystemService
from docker_ui.tasks import TaskRunner
from docker_ui.volume.service import VolumeService


@dataclass
class AppContext:
    """Services shared by the views, and one way to run an action."""

    connections: ConnectionService
    tasks: TaskRunner
    notifier: Notifier
    settings: SettingsStore
    registries: RegistryService
    images: ImageService
    containers: ContainerService
    volumes: VolumeService
    networks: NetworkService
    system: SystemService

    def run[T](  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        work: Callable[[], T],
        failure: str,
        success: str = "",
        done: Callable[[T], None] | None = None,
        label: str | None = None,
        undo: Callable[[], None] | None = None,
    ) -> None:
        """Run `work` off the main thread and report how it ended.

        Args:
            work: the blocking call.
            failure: headline if it raises.
            success: headline if it returns; nothing is reported when empty.
            done: receives the result on the main thread.
            label: marks a background operation, which is logged.
            undo: offered to the user after success.
        """

        def succeeded(result: T) -> None:
            if success:
                self.notifier.notify(success, undo=undo)
            if done is not None:
                done(result)

        def failed(error: Exception) -> None:
            title = (
                "Permission was not granted"
                if isinstance(error, PermissionRequiredError)
                else failure
            )
            self.notifier.notify(title, str(error))

        self.tasks.run(work, succeeded, failed, label)
