"""Small widget constructors shared by every view."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from docker_ui.ui.gtk import Adw, Gio, GLib, Gtk


def icon_button(icon: str, label: str, on_click: Callable[[], None]) -> Gtk.Button:
    """Return a flat icon-only button with a tooltip and accessibility label."""
    widget = Gtk.Button(icon_name=icon, tooltip_text=label, valign=Gtk.Align.CENTER)
    widget.add_css_class("flat")
    widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
    widget.connect("clicked", lambda _: on_click())
    return widget


def button(label: str, on_click: Callable[[], None], style: str | None = None) -> Gtk.Button:
    """Return a text button, optionally with a style class."""
    widget = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
    if style:
        widget.add_css_class(style)
    widget.connect("clicked", lambda _: on_click())
    return widget


def entry_row(title: str, text: str = "") -> Adw.EntryRow:
    """Return a labelled text entry."""
    row = Adw.EntryRow(title=title)
    row.set_text(text)
    submit_on_enter(row)
    return row


def submit_on_enter(row: Adw.EntryRow) -> None:
    """Let Enter in the entry submit the form dialog that holds it."""

    def activated(widget: Adw.EntryRow) -> None:
        dialog = widget.get_ancestor(Adw.Dialog)
        submit = getattr(dialog, "submit_from_entry", None)  # only forms have it
        if submit is not None:
            submit()

    row.connect("entry-activated", activated)


def switch_row(title: str, active: bool, subtitle: str = "") -> Adw.SwitchRow:
    """Return a labelled switch."""
    row = Adw.SwitchRow(title=title, subtitle=subtitle)
    row.set_active(active)
    return row


def combo_row(title: str, options: Sequence[str], selected: str = "") -> Adw.ComboRow:
    """Return a drop-down of strings."""
    row = Adw.ComboRow(title=title, model=Gtk.StringList.new(list(options)))
    if selected in options:
        row.set_selected(list(options).index(selected))
    return row


def combo_value(row: Adw.ComboRow) -> str:
    """Return the selected string of a `combo_row`, or ``""``."""
    item = row.get_selected_item()
    return "" if item is None else str(item.get_string())


def property_row(title: str, value: str) -> Adw.ActionRow:
    """Return a read-only title and value pair."""
    row = Adw.ActionRow(use_markup=False, subtitle_selectable=True)
    row.set_title(title)
    row.set_subtitle(value or "—")
    row.add_css_class("property")
    return row


def file_row(title: str, path: str = "") -> Adw.EntryRow:
    """Return a path entry with a button that opens the file chooser."""
    row = entry_row(title, path)

    def browse() -> None:
        def chosen(dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
            try:
                selected = dialog.open_finish(result)
            except GLib.Error:
                return  # the user closed the chooser
            row.set_text(selected.get_path() or "")

        Gtk.FileDialog().open(row.get_root(), None, chosen)

    row.add_suffix(icon_button("document-open-symbolic", f"Choose {title}", browse))
    return row


def save_file(parent: Gtk.Widget, name: str, on_path: Callable[[Path], None]) -> None:
    """Ask where to save a file."""

    def chosen(dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            selected = dialog.save_finish(result)
        except GLib.Error:
            return
        on_path(Path(selected.get_path()))

    Gtk.FileDialog(initial_name=name).save(parent.get_root(), None, chosen)


def open_file(parent: Gtk.Widget, on_path: Callable[[Path], None]) -> None:
    """Ask for an existing file."""

    def chosen(dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            selected = dialog.open_finish(result)
        except GLib.Error:
            return
        on_path(Path(selected.get_path()))

    Gtk.FileDialog().open(parent.get_root(), None, chosen)


class ListEditor(Adw.PreferencesGroup):
    """A growing list of one-line values, such as ``KEY=value`` pairs."""

    def __init__(self, title: str, hint: str, values: Sequence[str] = ()) -> None:
        """Show `values` and an add button."""
        super().__init__(title=title, description=hint)
        self._rows: list[Adw.EntryRow] = []
        self._title = title
        self.set_header_suffix(
            icon_button("list-add-symbolic", f"Add to {title}", lambda: self.add_value(""))
        )
        for value in values:
            self.add_value(value)

    def add_value(self, value: str) -> None:
        """Append one row."""
        row = entry_row(self._title, value)

        def remove() -> None:
            self._rows.remove(row)
            self.remove(row)

        row.add_suffix(icon_button("list-remove-symbolic", "Remove", remove))
        self._rows.append(row)
        self.add(row)

    def values(self) -> tuple[str, ...]:
        """Return the non-blank values."""
        return tuple(text for row in self._rows if (text := row.get_text().strip()))
