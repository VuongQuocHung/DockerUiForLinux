"""The GTK application: wire settings, services, polling and the window."""

from __future__ import annotations

import logging

from docker_ui import __version__
from docker_ui.connection.service import ConnectionService
from docker_ui.connection.store import ConnectionStore
from docker_ui.connection.systemd import SystemdUnitController
from docker_ui.container.service import ContainerService
from docker_ui.container.view import ContainerPage
from docker_ui.image.service import ImageService
from docker_ui.image.view import ImagePage
from docker_ui.network.service import NetworkService
from docker_ui.network.view import NetworkPage
from docker_ui.notifications import Notifier
from docker_ui.registry.secrets import KeyringSecretStore
from docker_ui.registry.service import RegistryService
from docker_ui.registry.view import RegistryPage
from docker_ui.settings import SettingsStore
from docker_ui.system.service import SystemService
from docker_ui.system.view import SystemPage
from docker_ui.tasks import TaskRunner
from docker_ui.ui.context import AppContext
from docker_ui.ui.gtk import Adw, GLib
from docker_ui.ui.resource_tabs import Tab
from docker_ui.ui.window import MainWindow
from docker_ui.volume.service import VolumeService
from docker_ui.volume.view import VolumePage

_LOGGER = logging.getLogger(__name__)

# GApplication requires a reverse-DNS id; "docker-ui" alone is not valid. See
# https://docs.gtk.org/gio/type_func.Application.id_is_valid.html.
APPLICATION_ID = "io.github.vuongquochung.docker-ui"
_AUTOCONNECT_SECONDS = 5


class DockerUiApplication(Adw.Application):
    """One instance per session; a second launch presents the first."""

    def __init__(self) -> None:
        """Create the application; widgets are built on startup."""
        super().__init__(application_id=APPLICATION_ID)
        self._context: AppContext | None = None
        self._window: MainWindow | None = None

    def do_startup(self) -> None:  # pylint: disable=arguments-differ
        """Create the services."""
        Adw.Application.do_startup(self)
        GLib.set_application_name("Docker UI")
        settings = SettingsStore()
        tasks = TaskRunner(GLib.idle_add)
        connections = ConnectionService(ConnectionStore(), SystemdUnitController())
        notifier = Notifier(
            lambda: self._window is not None and self._window.is_active(),
            lambda message: self._window.toast(message) if self._window else None,
            lambda: settings.settings.notifications,
        )
        registries = RegistryService(KeyringSecretStore())
        networks = NetworkService(connections)
        volumes = VolumeService(connections)
        self._context = AppContext(
            connections,
            tasks,
            notifier,
            settings,
            registries,
            ImageService(connections, registries),
            ContainerService(connections),
            volumes,
            networks,
            SystemService(connections, networks, volumes),
        )

    def do_activate(self) -> None:  # pylint: disable=arguments-differ
        """Show the window, creating it on the first activation."""
        if self._window is None:
            self._window = self._create_window()
        self._window.present()

    def do_shutdown(self) -> None:  # pylint: disable=arguments-differ
        """Stop background work and close the sessions."""
        if self._context is not None:
            self._context.tasks.shutdown()
            self._context.connections.close()
        Adw.Application.do_shutdown(self)

    def _create_window(self) -> MainWindow:
        context = self._context
        assert context is not None, "do_startup runs before do_activate"
        context.connections.discover()
        window = MainWindow(self, context, self._create_pages(context))
        for connection_id in context.connections.autoconnect_at_startup():
            GLib.idle_add(self._autoconnect, connection_id)
        GLib.timeout_add_seconds(_AUTOCONNECT_SECONDS, self._autoconnect_ready)
        return window

    def _create_pages(self, context: AppContext) -> tuple[Tab, ...]:
        return (
            RegistryPage(context),
            ImagePage(context),
            ContainerPage(context),
            VolumePage(context),
            NetworkPage(context),
            SystemPage(context),
        )

    def _autoconnect(self, connection_id: str) -> bool:
        if self._window is not None:
            self._window.connect_to(connection_id)
        return False

    def _autoconnect_ready(self) -> bool:
        if self._context is not None:
            for connection_id in self._context.connections.ready_to_autoconnect():
                self._autoconnect(connection_id)
        return True


def run(arguments: list[str]) -> int:
    """Run the application until it quits and return its exit status."""
    _LOGGER.info("Starting docker-ui %s", __version__)
    try:
        return DockerUiApplication().run(arguments)
    finally:
        _LOGGER.info("Exiting docker-ui %s", __version__)
