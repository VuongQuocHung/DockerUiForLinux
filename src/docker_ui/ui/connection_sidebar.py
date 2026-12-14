"""The vertical column of connection buttons."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from docker_ui.ui.gtk import Gtk

_SIZE = 48


@dataclass(frozen=True)
class SidebarItem:
    """What one button shows."""

    id: str
    initials: str
    name: str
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
            button = Gtk.ToggleButton(
                label=item.initials,
                tooltip_text=item.name if item.connected else f"{item.name} (not connected)",
                width_request=_SIZE,
                height_request=_SIZE,
                active=item.id == selected,
            )
            button.update_property([Gtk.AccessibleProperty.LABEL], [item.name])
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
