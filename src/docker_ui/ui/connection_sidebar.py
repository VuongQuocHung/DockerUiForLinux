"""The vertical column of connection buttons."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from docker_ui.ui.gtk import Gdk, Gtk

_SIZE = 48
# The theme's padding would make a button with a word under it wider than tall.
_CSS = """
button.connection { padding: 2px 0; }
button.connection .scope { font-size: 0.7em; font-weight: normal; }
"""


@dataclass(frozen=True)
class SidebarItem:
    """What one button shows."""

    id: str
    initials: str
    name: str
    scope: str
    connected: bool
    enabled: bool


class ConnectionSidebar(Gtk.Box):
    """One square button per connection, and an add button last."""

    def __init__(self, on_select: Callable[[str], None], on_add: Callable[[], None]) -> None:
        """Create an empty column."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.set_margin_top(6)
        self.set_margin_bottom(6)
        self.set_halign(Gtk.Align.CENTER)
        self._on_select = on_select
        self._on_add = on_add
        self._shown: tuple[object, ...] = ()
        _load_css()
        self.set_items((), "")

    def set_items(self, items: Sequence[SidebarItem], selected: str) -> None:
        """Rebuild the buttons when something visible changed."""
        state = (tuple(items), selected)
        if state == self._shown:
            return
        self._shown = state
        while child := self.get_first_child():
            self.remove(child)
        for item in items:
            description = f"{item.name} ({item.scope})"
            button = Gtk.ToggleButton(
                child=_face(item),
                tooltip_text=description if item.connected else f"{description}, not connected",
                width_request=_SIZE,
                height_request=_SIZE,
                active=item.id == selected,
            )
            button.add_css_class("connection")
            button.update_property([Gtk.AccessibleProperty.LABEL], [description])
            if not item.enabled:
                button.set_opacity(0.4)
            elif not item.connected:
                button.add_css_class("flat")
            button.connect("clicked", self._clicked, item.id)
            self.append(button)
        add = Gtk.Button(
            icon_name="list-add-symbolic",
            tooltip_text="Add connection",
            width_request=_SIZE,
            height_request=_SIZE,
        )
        add.update_property([Gtk.AccessibleProperty.LABEL], ["Add connection"])
        add.connect("clicked", lambda _: self._on_add())
        self.append(add)

    def _clicked(self, button: Gtk.ToggleButton, connection_id: str) -> None:
        button.set_active(True)  # a selected button cannot be toggled off
        self._on_select(connection_id)


def _face(item: SidebarItem) -> Gtk.Box:
    """Stack the initials over the scope."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
    box.append(Gtk.Label(label=item.initials))
    scope = Gtk.Label(label=item.scope)
    scope.add_css_class("scope")
    box.append(scope)
    return box


def _load_css() -> None:
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_string(_CSS)
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
