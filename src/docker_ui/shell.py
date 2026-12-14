"""The top bar icon: a StatusNotifierItem with its menu, both served with Gio.

The GNOME extension "AppIndicator and KStatusNotifierItem Support" draws it.
See https://www.freedesktop.org/wiki/Specifications/StatusNotifierItem/ and
the ``com.canonical.dbusmenu`` interface it names. ``gi`` is imported when the
icon starts, so the menu rules can be tested without GTK.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_LOGGER = logging.getLogger(__name__)

ITEM_ID = "docker-ui"
CATEGORY = "ApplicationStatus"
ICON_DIRECTORY = Path(__file__).parent / "data" / "icons"
# GNOME Shell only finds a file that lies directly in IconThemePath: there is no
# index.theme to describe sub-directories.
TRAY_ICON_DIRECTORY = ICON_DIRECTORY / "hicolor" / "scalable" / "apps"
_ITEM_PATH = "/StatusNotifierItem"
_MENU_PATH = "/MenuBar"
_WATCHER = "org.kde.StatusNotifierWatcher"
_WATCHER_PATH = "/StatusNotifierWatcher"

STATUS_ID, OPEN_ID, QUIT_ID = 1, 2, 3

_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="ProvideXdgActivationToken"><arg type="s" direction="in"/></method>
    <method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="SecondaryActivate">
      <arg type="i" direction="in"/><arg type="i" direction="in"/>
    </method>
    <method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
    <signal name="NewStatus"><arg type="s"/></signal>
    <signal name="NewToolTip"/>
  </interface>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/>
      <arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg type="ai" direction="in"/><arg type="as" direction="in"/>
      <arg type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg type="i" direction="in"/><arg type="s" direction="in"/>
      <arg type="v" direction="in"/><arg type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg type="a(isvu)" direction="in"/><arg type="ai" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg type="i" direction="in"/><arg type="b" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg type="ai" direction="in"/>
      <arg type="ai" direction="out"/><arg type="ai" direction="out"/>
    </method>
    <signal name="LayoutUpdated"><arg type="u"/><arg type="i"/></signal>
  </interface>
</node>
"""


@dataclass(frozen=True)
class MenuItem:
    """One entry of the menu."""

    id: int
    label: str
    enabled: bool = True


def menu_items(connection_name: str) -> tuple[MenuItem, ...]:
    """Return the three entries: status, open and quit.

    Args:
        connection_name: the focused connection when it is connected, else "".
    """
    status = connection_name or "Not connected"
    return (
        # A single underscore would mark the next letter as a mnemonic.
        MenuItem(STATUS_ID, status.replace("_", "__"), enabled=False),
        MenuItem(OPEN_ID, "Open Main Window"),
        MenuItem(QUIT_ID, "Quit"),
    )


class AppShell:  # pylint: disable=too-many-instance-attributes
    """Keep the icon on the top bar while the process runs."""

    def __init__(self, on_activate: Callable[[str], None], on_quit: Callable[[], None]) -> None:
        """Remember what the menu entries do; nothing is exported yet.

        Args:
            on_activate: shows the window; gets the XDG activation token the
                desktop handed over, or "", so that the window may take focus.
            on_quit: ends the process.
        """
        self._on_activate = on_activate
        self._on_quit = on_quit
        self._connection_name = ""
        self._token = ""
        self._revision = 1
        self._status = "Active"
        self._bus: Any = None
        self._objects: list[int] = []
        self._watch = 0
        self._available = False

    @property
    def available(self) -> bool:
        """Tell whether something on the desktop is showing tray icons."""
        return self._available

    def start(self, bus: Any = None) -> None:
        """Export the item and register it, now or once a watcher appears."""
        from gi.repository import Gio, GLib  # pylint: disable=import-outside-toplevel

        try:
            bus = bus or Gio.bus_get_sync(Gio.BusType.SESSION, None)
            item, menu = Gio.DBusNodeInfo.new_for_xml(_XML).interfaces
            self._objects = [
                bus.register_object(_ITEM_PATH, item, self._call, self._item_property, None),
                bus.register_object(_MENU_PATH, menu, self._call, self._menu_property, None),
            ]
            owned = bus.call_sync(
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "NameHasOwner",
                GLib.Variant("(s)", (_WATCHER,)),
                None,
                Gio.DBusCallFlags.NONE,
                5000,
                None,
            )
        except GLib.Error as error:
            _LOGGER.warning("No top bar icon: %s", error.message)
            return
        self._bus = bus
        self._available = bool(owned.unpack()[0])
        if not self._available:
            _LOGGER.warning("No tray on this desktop; enable the AppIndicator extension")
        self._watch = Gio.bus_watch_name_on_connection(
            bus, _WATCHER, Gio.BusNameWatcherFlags.NONE, self._appeared, self._vanished
        )

    def set_connection(self, connection_name: str) -> None:
        """Update the status line of the menu."""
        if connection_name == self._connection_name:
            return
        self._connection_name = connection_name
        self._revision += 1
        if self._bus is not None:
            self._emit(_MENU_PATH, "com.canonical.dbusmenu", "LayoutUpdated", (self._revision, 0))
            self._emit(_ITEM_PATH, "org.kde.StatusNotifierItem", "NewToolTip", None)

    def stop(self) -> None:
        """Take the icon off the top bar."""
        if self._bus is None:
            return
        from gi.repository import Gio  # pylint: disable=import-outside-toplevel

        self._status = "Passive"
        self._emit(_ITEM_PATH, "org.kde.StatusNotifierItem", "NewStatus", ("Passive",))
        Gio.bus_unwatch_name(self._watch)
        for identifier in self._objects:
            self._bus.unregister_object(identifier)
        self._bus = None
        self._available = False

    def _emit(
        self, path: str, interface: str, signal: str, values: tuple[object, ...] | None
    ) -> None:
        from gi.repository import GLib  # pylint: disable=import-outside-toplevel

        signatures = {"LayoutUpdated": "(ui)", "NewStatus": "(s)"}
        parameters = None if values is None else GLib.Variant(signatures[signal], values)
        self._bus.emit_signal(None, path, interface, signal, parameters)

    def _appeared(self, bus: Any, *_: object) -> None:
        from gi.repository import Gio, GLib  # pylint: disable=import-outside-toplevel

        self._available = True

        def registered(source: Any, result: Any) -> None:
            try:
                source.call_finish(result)
            except GLib.Error as error:
                self._available = False
                _LOGGER.warning("Could not register the top bar icon: %s", error.message)
            else:
                _LOGGER.info("Top bar icon registered")

        bus.call(
            _WATCHER,
            _WATCHER_PATH,
            _WATCHER,
            "RegisterStatusNotifierItem",
            GLib.Variant("(s)", (bus.get_unique_name(),)),
            None,
            Gio.DBusCallFlags.NONE,
            -1,
            None,
            registered,
        )

    def _vanished(self, *_: object) -> None:
        # GNOME disables extensions on the lock screen; the watcher returns later.
        self._available = False

    def _item_property(
        self, _bus: Any, _sender: str, _path: str, _interface: str, name: str
    ) -> Any:
        from gi.repository import GLib  # pylint: disable=import-outside-toplevel

        status = self._connection_name or "Not connected"
        values = {
            "Category": ("s", CATEGORY),
            "Id": ("s", ITEM_ID),
            "Title": ("s", "Docker UI"),
            "Status": ("s", self._status),
            "WindowId": ("i", 0),
            "IconName": ("s", ITEM_ID),
            "IconThemePath": ("s", str(TRAY_ICON_DIRECTORY)),
            "OverlayIconName": ("s", ""),
            "AttentionIconName": ("s", ""),
            "ToolTip": ("(sa(iiay)ss)", (ITEM_ID, [], "Docker UI", status)),
            "ItemIsMenu": ("b", False),
            "Menu": ("o", _MENU_PATH),
        }
        return GLib.Variant(*values[name])

    def _menu_property(
        self, _bus: Any, _sender: str, _path: str, _interface: str, name: str
    ) -> Any:
        from gi.repository import GLib  # pylint: disable=import-outside-toplevel

        values = {
            "Version": ("u", 3),
            "TextDirection": ("s", "ltr"),
            "Status": ("s", "normal"),
            "IconThemePath": ("as", []),
        }
        return GLib.Variant(*values[name])

    def _call(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        _bus: Any,
        _sender: str,
        _path: str,
        interface: str,
        method: str,
        parameters: Any,
        invocation: Any,
    ) -> None:
        arguments = parameters.unpack()
        if interface == "com.canonical.dbusmenu":
            invocation.return_value(self._menu_reply(method, arguments))
            return
        if method == "ProvideXdgActivationToken":
            self._token = arguments[0]
        elif method == "Activate":
            self._later(self._activate)
        invocation.return_value(None)

    def _menu_reply(self, method: str, arguments: tuple[Any, ...]) -> Any:
        from gi.repository import GLib  # pylint: disable=import-outside-toplevel

        items = menu_items(self._connection_name)
        if method == "GetLayout":
            return GLib.Variant("(u(ia{sv}av))", (self._revision, self._layout(arguments[0])))
        if method == "GetGroupProperties":
            wanted = arguments[0] or [item.id for item in items]
            entries = [(item.id, self._properties(item)) for item in items if item.id in wanted]
            return GLib.Variant("(a(ia{sv}))", (entries,))
        if method == "GetProperty":
            identifier, name = arguments
            found = next((item for item in items if item.id == identifier), None)
            value = None if found is None else self._properties(found).get(name)
            return GLib.Variant("(v)", (value or GLib.Variant("s", ""),))
        if method in ("Event", "EventGroup"):
            events = [arguments] if method == "Event" else arguments[0]
            for identifier, event, _data, _time in events:
                self._clicked(identifier, event)
            return None if method == "Event" else GLib.Variant("(ai)", ([],))
        if method == "AboutToShowGroup":
            return GLib.Variant("(aiai)", ([], []))
        return GLib.Variant("(b)", (False,))  # AboutToShow

    def _clicked(self, identifier: int, event: str) -> None:
        action = {OPEN_ID: self._activate, QUIT_ID: self._on_quit}.get(identifier)
        if event == "clicked" and action is not None:
            self._later(action)

    def _activate(self) -> None:
        token, self._token = self._token, ""
        self._on_activate(token)

    @staticmethod
    def _later(action: Callable[[], None]) -> None:
        """Run the action after the reply, so quitting leaves no caller waiting."""
        from gi.repository import GLib  # pylint: disable=import-outside-toplevel

        def run() -> bool:
            action()
            return False

        GLib.idle_add(run)

    @staticmethod
    def _properties(item: MenuItem) -> dict[str, Any]:
        from gi.repository import GLib  # pylint: disable=import-outside-toplevel

        return {
            "label": GLib.Variant("s", item.label),
            "enabled": GLib.Variant("b", item.enabled),
            "visible": GLib.Variant("b", True),
        }

    def _layout(self, parent: int) -> tuple[int, dict[str, Any], list[Any]]:
        from gi.repository import GLib  # pylint: disable=import-outside-toplevel

        items = menu_items(self._connection_name)
        for item in items:
            if item.id == parent:
                return item.id, self._properties(item), []
        children = [
            GLib.Variant("(ia{sv}av)", (item.id, self._properties(item), [])) for item in items
        ]
        return 0, {"children-display": GLib.Variant("s", "submenu")}, children
