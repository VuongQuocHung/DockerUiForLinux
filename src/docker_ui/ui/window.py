"""The main window: connection sidebar on the left, resource tabs beside it."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial

from docker_ui import __version__
from docker_ui.connection.model import Connection
from docker_ui.connection.view import (
    ConnectionForm,
    confirm_delete_connection,
    show_connection,
)
from docker_ui.runtime.base import PermissionRequiredError, RuntimeKind
from docker_ui.ui.connection_sidebar import ConnectionSidebar, SidebarItem
from docker_ui.ui.context import AppContext
from docker_ui.ui.dialogs import confirm
from docker_ui.ui.gtk import Adw, Gio, Gtk, Pango
from docker_ui.ui.preferences import show_preferences
from docker_ui.ui.resource_tabs import ResourceTabs, Tab
from docker_ui.ui.shortcuts import TAB_COUNT
from docker_ui.ui.widgets import button

_SIDEBAR_WIDTH = 72
_NARROW = "max-width: 820sp"


class MainWindow(Adw.ApplicationWindow):  # pylint: disable=too-many-instance-attributes
    """Arrange the views; the rules live in the services."""

    def __init__(
        self,
        application: Adw.Application,
        context: AppContext,
        pages: tuple[Tab, ...],
        on_focus_changed: Callable[[str], None],
    ) -> None:
        """Build the window around the given resource pages."""
        super().__init__(application=application, title="Docker UI", icon_name="docker-ui")
        self.set_default_size(1000, 680)
        self.set_size_request(360, 480)
        self._context = context
        self._service = context.connections
        self._selected = ""
        self._connecting: set[str] = set()
        self._on_focus_changed = on_focus_changed
        self._tabs = ResourceTabs(pages)
        self._sidebar = ConnectionSidebar(self.select, self.add_connection)
        self._split = Adw.NavigationSplitView(
            min_sidebar_width=_SIDEBAR_WIDTH, max_sidebar_width=_SIDEBAR_WIDTH
        )
        self._split.set_sidebar(self._build_sidebar())
        # When narrow, start on the resources; back leads to the connections.
        self._split.set_show_content(True)
        self._toasts = Adw.ToastOverlay(child=self._split)
        self.set_content(self._toasts)
        self._add_actions()
        self._add_breakpoint()
        self.refresh_connections()

    def toast(self, message: str, undo: Callable[[], None] | None = None) -> None:
        """Show a short message inside the window, with an Undo button if given."""
        toast = Adw.Toast(title=message, use_markup=False)
        if undo is not None:
            toast.set_button_label("Undo")
            toast.connect("button-clicked", lambda _: undo())
        self._toasts.add_toast(toast)

    def select(self, connection_id: str) -> None:
        """Switch to another connection."""
        if connection_id != self._selected:
            self._service.switch_to(connection_id)
        self._selected = connection_id
        self._split.set_show_content(True)
        self.refresh_connections()

    def add_connection(self) -> None:
        """Open the dialog that adds a profile."""

        def saved(connection_id: str, connect: bool) -> None:
            self.select(connection_id)
            if connect:
                self.connect_to(connection_id)

        ConnectionForm(self._context, saved).present(self)

    def connect_to(self, connection_id: str) -> None:
        """Open a session in the background."""
        if connection_id in self._connecting:
            return
        self._connecting.add(connection_id)
        name = self._service.get(connection_id).display_name
        self.refresh_connections()

        def done(_: object) -> None:
            self._connecting.discard(connection_id)
            self.refresh_connections()

        def failed(error: Exception) -> None:
            self._connecting.discard(connection_id)
            title = (
                "Permission was not granted"
                if isinstance(error, PermissionRequiredError)
                else f"Could not connect to {name}"
            )
            self._context.notifier.notify(title, str(error))
            self.refresh_connections()

        self._context.tasks.run(lambda: self._service.connect(connection_id), done, failed)

    def refresh_connections(self) -> None:
        """Redraw everything that depends on the profiles and sessions."""
        connections = self._service.connections()
        ids = [item.id for item in connections]
        if self._selected not in ids:
            live = [i for i in ids if self._service.runtime(i) is not None]
            self._selected = (live or ids or [""])[0]
        self._sidebar.set_items(
            [
                SidebarItem(
                    item.id,
                    item.initials,
                    item.display_name,
                    item.scope,
                    self._service.runtime(item.id) is not None,
                    item.enabled,
                )
                for item in connections
            ],
            self._selected,
        )
        current = next((item for item in connections if item.id == self._selected), None)
        connected = current is not None and self._service.runtime(current.id) is not None
        self._connection_bar.set_visible(current is not None)
        if current is not None:
            self._connection_bar.set_label(f"{current.display_name} · {current.scope}")
            self._connection_bar.set_tooltip_text(current.endpoint)
        if current is None:
            self._body.set_visible_child_name("welcome")
        elif connected:
            self._body.set_visible_child_name("tabs")
        else:
            self._show_offline(current)
            self._body.set_visible_child_name("offline")
        self._tabs.set_connection(self._selected if connected else "")
        self._tabs.header.set_visible(connected)
        self._tabs.switcher.set_visible(connected)
        self._content_page.set_title(current.display_name if current else "Docker UI")
        self._update_menu(current, connected)
        self._on_focus_changed(current.display_name if current and connected else "")

    def _build_sidebar(self) -> Adw.NavigationPage:
        header = Adw.HeaderBar(show_title=False)
        scroller = Gtk.ScrolledWindow(child=self._sidebar, hscrollbar_policy=Gtk.PolicyType.NEVER)
        sidebar_view = Adw.ToolbarView(content=scroller)
        sidebar_view.add_top_bar(header)

        self._header = Adw.HeaderBar(title_widget=self._tabs.switcher)
        self._header.pack_start(self._tabs.header)
        self._menu_button = Gtk.MenuButton(
            icon_name="open-menu-symbolic", tooltip_text="Main menu", primary=True
        )
        self._menu_button.update_property([Gtk.AccessibleProperty.LABEL], ["Main menu"])
        self._header.pack_end(self._menu_button)

        welcome = Adw.StatusPage(
            title="No connections",
            description="Add a Docker or Podman connection to begin.",
            icon_name="network-server-symbolic",
        )
        create = button("Add Connection", self.add_connection, "suggested-action")
        create.add_css_class("pill")
        create.set_halign(Gtk.Align.CENTER)
        welcome.set_child(create)

        self._offline = Adw.StatusPage(icon_name="network-offline-symbolic")
        actions = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        self._connect_button = button(
            "Connect", lambda: self.connect_to(self._selected), "suggested-action"
        )
        self._start_button = button("Start Runtime", self._start_runtime)
        for widget in (self._connect_button, self._start_button):
            widget.add_css_class("pill")
            actions.append(widget)
        self._offline.set_child(actions)

        self._body = Gtk.Stack()
        self._body.add_named(welcome, "welcome")
        self._body.add_named(self._offline, "offline")
        self._body.add_named(self._tabs.stack, "tabs")

        # Which daemon the tabs act on.
        self._connection_bar = Gtk.Label(
            ellipsize=Pango.EllipsizeMode.MIDDLE, margin_start=12, margin_end=12, margin_bottom=6
        )
        self._connection_bar.add_css_class("caption-heading")
        self._connection_bar.add_css_class("dim-label")

        content = Adw.ToolbarView(content=self._body)
        content.add_top_bar(self._header)
        content.add_top_bar(self._connection_bar)
        content.add_bottom_bar(self._tabs.switcher_bar)
        self._content_page = Adw.NavigationPage(title="Docker UI", child=content)
        self._split.set_content(self._content_page)
        return Adw.NavigationPage(title="Connections", child=sidebar_view)

    def _add_breakpoint(self) -> None:
        breakpoint_ = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(_NARROW))
        breakpoint_.add_setter(self._split, "collapsed", True)
        breakpoint_.add_setter(self._tabs.switcher_bar, "reveal", True)
        # Too narrow for the switcher: the title replaces it in the header.
        breakpoint_.connect("apply", lambda _: self._header.set_title_widget(None))
        breakpoint_.connect("unapply", lambda _: self._header.set_title_widget(self._tabs.switcher))
        self.add_breakpoint(breakpoint_)

    def _show_offline(self, connection: Connection) -> None:
        connecting = connection.id in self._connecting
        if not connection.enabled:
            title, description = "Connection disabled", "Enable it from the main menu."
        elif connecting:
            title, description = "Connecting…", connection.endpoint
        else:
            title, description = "Not connected", connection.endpoint
        self._offline.set_title(title)
        self._offline.set_description(description.replace("&", "&amp;"))
        self._connect_button.set_visible(connection.enabled)
        self._connect_button.set_sensitive(not connecting)
        self._start_button.set_visible(self._service.can_control(connection))

    def _add_actions(self) -> None:
        for name, handler in (
            ("details", self._show_details),
            ("edit", self._edit),
            ("delete", self._delete),
            ("toggle-enabled", self._toggle_enabled),
            ("toggle-connected", self._toggle_connected),
            ("start-runtime", self._start_runtime),
            ("stop-runtime", self._stop_runtime),
            ("preferences", self._preferences),
            ("about", self._about),
            ("new", self._new_resource),
            *((f"tab{index + 1}", partial(self._show_tab, index)) for index in range(TAB_COUNT)),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _a, _p, call=handler: call())
            self.add_action(action)

    def _new_resource(self) -> None:
        if self._body.get_visible_child_name() == "tabs":
            self._tabs.create()

    def _show_tab(self, index: int) -> None:
        if self._body.get_visible_child_name() == "tabs":
            self._tabs.show(index)

    def _update_menu(self, current: Connection | None, connected: bool) -> None:
        menu = Gio.Menu()
        if current is not None:
            section = Gio.Menu()
            section.append("Connection Details", "win.details")
            section.append("Edit Connection", "win.edit")
            section.append("Disconnect" if connected else "Connect", "win.toggle-connected")
            section.append("Disable" if current.enabled else "Enable", "win.toggle-enabled")
            if self._service.can_control(current):
                section.append("Start Runtime", "win.start-runtime")
                section.append("Stop Runtime", "win.stop-runtime")
            section.append("Delete Connection", "win.delete")
            menu.append_section(None, section)
        application = Gio.Menu()
        application.append("Preferences", "win.preferences")
        application.append("About Docker UI", "win.about")
        menu.append_section(None, application)
        self._menu_button.set_menu_model(menu)

    def _current(self) -> Connection:
        return self._service.get(self._selected)

    def _show_details(self) -> None:
        show_connection(self._context, self, self._current())

    def _edit(self) -> None:
        def saved(connection_id: str, _: bool) -> None:
            self.refresh_connections()
            connection = self._service.get(connection_id)
            wanted = connection.enabled and connection.autoconnect
            if wanted and self._service.runtime(connection_id) is None:
                self.connect_to(connection_id)

        ConnectionForm(self._context, saved, self._current()).present(self)

    def _delete(self) -> None:
        confirm_delete_connection(self._context, self, self._current(), self.refresh_connections)

    def _toggle_enabled(self) -> None:
        connection = self._current()
        self._service.set_enabled(connection.id, not connection.enabled)
        self.refresh_connections()

    def _toggle_connected(self) -> None:
        if self._service.runtime(self._selected) is None:
            self.connect_to(self._selected)
        else:
            self._service.disconnect(self._selected)
            self.refresh_connections()

    def _start_runtime(self) -> None:
        connection = self._current()
        self._context.run(
            lambda: self._service.start_runtime(connection.id),
            f"Could not start {connection.display_name}",
            "Runtime started",
            done=lambda _: self.refresh_connections(),
        )

    def _stop_runtime(self) -> None:
        connection = self._current()

        def stop() -> None:
            self._context.run(
                lambda: self._service.stop_runtime(connection.id),
                f"Could not stop {connection.display_name}",
                "Runtime stopped",
                done=lambda _: self.refresh_connections(),
            )

        confirm(
            self,
            f"Stop {connection.runtime.value.title()}?",
            # Podman has no daemon: its containers outlive the API service.
            (
                "Running containers keep running; only the API service stops."
                if connection.runtime is RuntimeKind.PODMAN
                else "Running containers of this runtime are stopped with it."
            ),
            "Stop",
            stop,
        )

    def _preferences(self) -> None:
        show_preferences(self._context, self)

    def _about(self) -> None:
        Adw.AboutDialog(
            application_name="Docker UI",
            application_icon="docker-ui",
            version=__version__,
            website="https://github.com/VuongQuocHung/DockerUiForLinux",
            license_type=Gtk.License.MIT_X11,
        ).present(self)
