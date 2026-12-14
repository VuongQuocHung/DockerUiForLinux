"""One tab per kind of resource of the selected connection."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from docker_ui.ui.gtk import Adw, Gtk


class Tab(Protocol):
    """A page the tab bar can host; implemented by GTK widgets."""

    name: str
    title: str
    icon: str
    header: Gtk.Box

    def set_connection(self, connection_id: str) -> None:
        """Show another connection, or nothing with an empty id."""

    def create(self) -> None:
        """Open the tab's main action; some tabs have none."""


class ResourceTabs:
    """The view stack, its switchers and the header controls of each tab."""

    def __init__(self, pages: Sequence[Tab]) -> None:
        """Add the pages in order."""
        self.pages = tuple(pages)
        self.stack = Adw.ViewStack()
        self.header = Gtk.Stack(hhomogeneous=False)
        for page in self.pages:
            self.stack.add_titled_with_icon(page, page.name, page.title, page.icon)
            self.header.add_named(page.header, page.name)
        self.switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.NARROW)
        self.switcher_bar = Adw.ViewSwitcherBar(stack=self.stack)
        self.stack.connect("notify::visible-child-name", self._changed)

    def set_connection(self, connection_id: str) -> None:
        """Switch every page to another connection."""
        for page in self.pages:
            page.set_connection(connection_id)

    def show(self, index: int) -> None:
        """Switch to the tab at a position."""
        if index < len(self.pages):
            self.stack.set_visible_child_name(self.pages[index].name)

    def create(self) -> None:
        """Run the main action of the visible tab."""
        name = self.stack.get_visible_child_name()
        for page in self.pages:
            if page.name == name:
                page.create()

    def _changed(self, *_: object) -> None:
        self.header.set_visible_child_name(self.stack.get_visible_child_name())
