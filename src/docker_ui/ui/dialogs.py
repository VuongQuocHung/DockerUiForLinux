"""Confirmation, form and read-only dialogs, following the GNOME HIG.

See https://developer.gnome.org/hig/patterns/feedback/dialogs.html.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from docker_ui.ui.gtk import Adw, Gtk
from docker_ui.ui.widgets import button, property_row


def confirm(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    parent: Gtk.Widget,
    heading: str,
    body: str,
    verb: str,
    action: Callable[[], None],
    extra: Gtk.Widget | None = None,
) -> Adw.AlertDialog:
    """Ask before a destructive action.

    Escape cancels, and Enter does not trigger the destructive button.
    """
    dialog = Adw.AlertDialog(heading=heading, body=body)
    dialog.add_response("cancel", "Cancel")
    dialog.add_response("confirm", verb)
    dialog.set_response_appearance("confirm", Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response("cancel")
    dialog.set_close_response("cancel")
    if extra is not None:
        dialog.set_extra_child(extra)

    def respond(_: Adw.AlertDialog, response: str) -> None:
        if response == "confirm":
            action()

    dialog.connect("response", respond)
    dialog.present(parent)
    return dialog


class PageDialog(Adw.Dialog):
    """A dialog with a header bar and a scrollable preferences page."""

    def __init__(self, title: str, width: int = 520) -> None:
        """Build the empty dialog."""
        super().__init__(title=title, content_width=width, content_height=560)
        self.header = Adw.HeaderBar()
        self.page = Adw.PreferencesPage()
        self.banner = Adw.Banner()
        self.view = Adw.ToolbarView(content=self.page)
        self.view.add_top_bar(self.header)
        self.view.add_top_bar(self.banner)
        self.set_child(self.view)

    def group(self, title: str = "", description: str = "") -> Adw.PreferencesGroup:
        """Append and return a new group."""
        group = Adw.PreferencesGroup(title=title, description=description)
        self.page.add(group)
        return group

    def collapsed(self, title: str, subtitle: str = "") -> Adw.ExpanderRow:
        """Append and return a section that starts closed, for rare options."""
        expander = Adw.ExpanderRow(title=title, subtitle=subtitle)
        self.group().add(expander)
        return expander

    def properties(self, title: str, values: Sequence[tuple[str, str]]) -> None:
        """Append a group of read-only values."""
        group = self.group(title)
        for name, value in values:
            group.add(property_row(name, value))

    def show_error(self, message: str) -> None:
        """Show or, with an empty message, hide the error banner."""
        self.banner.set_title(message)
        self.banner.set_use_markup(False)
        self.banner.set_revealed(bool(message))


class FormDialog(PageDialog):
    """An action dialog: cancel on one side, the verb on the other."""

    def __init__(self, title: str, verb: str, submit: Callable[[], None]) -> None:
        """Create the dialog; `submit` runs when the verb is pressed.

        `submit` raises ``ValueError`` to keep the dialog open with a message.
        """
        super().__init__(title)
        self._submit = submit
        self.header.set_show_start_title_buttons(False)
        self.header.set_show_end_title_buttons(False)
        self.header.pack_start(button("Cancel", self.close))
        self.action = button(verb, self._activate, "suggested-action")
        self.header.pack_end(self.action)

    def set_valid(self, valid: bool) -> None:
        """Enable the verb only when the required fields are filled in."""
        self.action.set_sensitive(valid)

    def require(self, *rows: Adw.EntryRow) -> None:
        """Enable the verb only while all `rows` have text."""

        def check(*_: object) -> None:
            self.set_valid(all(row.get_text().strip() for row in rows))

        for row in rows:
            row.connect("changed", check)
        check()

    def submit_from_entry(self) -> None:
        """Do what the verb does, while it is enabled."""
        if self.action.get_sensitive():
            self._activate()

    def _activate(self) -> None:
        try:
            self._submit()
        except ValueError as error:
            self.show_error(str(error))
            return
        self.close()
