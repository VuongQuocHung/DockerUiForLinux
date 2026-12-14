"""The GTK application: wire settings, services, polling and the window."""

from __future__ import annotations

import logging
from collections.abc import Callable

from docker_ui import __version__
from docker_ui.autostart import set_autostart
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
from docker_ui.shell import ICON_DIRECTORY, AppShell
from docker_ui.system.service import SystemService
from docker_ui.system.view import SystemPage
from docker_ui.tasks import TaskRunner
from docker_ui.ui.context import AppContext
from docker_ui.ui.gtk import Adw, Gdk, Gio, GLib, Gtk
from docker_ui.ui.resource_tabs import Tab
from docker_ui.ui.shortcuts import set_shortcuts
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
        self._shell = AppShell(self._show_window, self._quit_from_shell)

    def do_startup(self) -> None:  # pylint: disable=arguments-differ
        """Create the services."""
        Adw.Application.do_startup(self)
        GLib.set_application_name("Docker UI")
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        theme.add_search_path(str(ICON_DIRECTORY))
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: self.quit())
        self.add_action(quit_action)
        set_shortcuts(self)
        settings = SettingsStore()
        if settings.settings.autostart:
            _refresh_autostart()
        tasks = TaskRunner(GLib.idle_add)
        connections = ConnectionService(ConnectionStore(), SystemdUnitController())
        notifier = Notifier(
            lambda: self._window is not None and self._window.is_active(),
            self._toast,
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
        self._shell.start(self.get_dbus_connection())

    def do_activate(self) -> None:  # pylint: disable=arguments-differ
        """Show the window, creating it on the first activation."""
        if self._window is None:
            self._window = self._create_window()
        self._window.present()

    def do_shutdown(self) -> None:  # pylint: disable=arguments-differ
        """Remove the icon, stop background work and close the sessions."""
        self._shell.stop()
        if self._context is not None:
            self._context.tasks.shutdown()
            self._context.connections.close()
        Adw.Application.do_shutdown(self)

    def _create_window(self) -> MainWindow:
        context = self._context
        assert context is not None, "do_startup runs before do_activate"
        context.connections.discover()
        pages = self._create_pages(context)
        window = MainWindow(self, context, pages, self._shell.set_connection)
        window.connect("close-request", self._close_requested)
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

    def _toast(self, message: str, undo: Callable[[], None] | None = None) -> None:
        if self._window is not None:
            self._window.toast(message, undo)

    def _close_requested(self, window: MainWindow) -> bool:
        context = self._context
        assert context is not None, "the window exists only after startup"
        # Without a tray there would be no way back to a hidden window.
        if context.settings.settings.run_in_background and self._shell.available:
            window.set_visible(False)
            return True
        return False

    def _show_window(self, token: str) -> None:
        if token and self._window is not None:
            self._window.set_startup_id(token)
        self.activate()

    def _quit_from_shell(self) -> None:
        _LOGGER.info("Quit from the top bar")
        self.quit()

    def _autoconnect(self, connection_id: str) -> bool:
        if self._window is not None:
            self._window.connect_to(connection_id)
        return False

    def _autoconnect_ready(self) -> bool:
        if self._context is not None:
            for connection_id in self._context.connections.ready_to_autoconnect():
                self._autoconnect(connection_id)
        return True


def _refresh_autostart() -> None:
    """Rewrite the entry in case the executable moved."""
    try:
        set_autostart(True)
    except OSError:
        _LOGGER.warning("Could not write the autostart entry", exc_info=True)


def run(arguments: list[str]) -> int:
    """Run the application until it quits and return its exit status."""
    _LOGGER.info("Starting docker-ui %s", __version__)
    try:
        return DockerUiApplication().run(arguments)
    finally:
        _LOGGER.info("Exiting docker-ui %s", __version__)
