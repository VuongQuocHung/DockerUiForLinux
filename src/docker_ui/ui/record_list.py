"""The sortable, checkable list used by every resource tab.

Rows are updated in place, so the check marks, the scroll position and the
expanded groups survive each poll. See
https://developer.gnome.org/hig/patterns/containers/list-column-views.html.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import ClassVar

from docker_ui.ui.gtk import Adw, Gio, GObject, Gtk, Pango
from docker_ui.ui.widgets import button, icon_button


@dataclass(frozen=True)
class Cell:
    """Primary text, optional secondary text and the value to sort by."""

    text: str
    detail: str = ""
    order: float | None = None

    @property
    def sort_key(self) -> tuple[float, str]:
        """Return the number when there is one, else the folded text."""
        return (self.order or 0.0, "") if self.order is not None else (0.0, self.text.casefold())


@dataclass(frozen=True)
class Record:
    """One row. A record with `children` is a group, such as a compose project."""

    key: str
    cells: tuple[Cell, ...]
    stoppable: bool = False
    deletable: bool = True
    children: tuple[Record, ...] | None = None


@dataclass(frozen=True)
class EmptyState:
    """What an empty list says and offers."""

    title: str
    description: str
    icon: str
    action: str = ""


class _Row(GObject.Object):
    __gsignals__: ClassVar = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, record: Record) -> None:
        super().__init__()
        self.record = record
        self.checked = False
        self.children: Gio.ListStore | None = None
        if record.children is not None:
            self.children = Gio.ListStore(item_type=_Row)
            _sync(self.children, record.children)

    def update(self, record: Record) -> bool:
        """Take the new data; tell whether anything changed."""
        if record == self.record:
            return False
        self.record = record
        if self.children is not None:
            _sync(self.children, record.children or ())
        self.emit("changed")
        return True


def _sync(store: Gio.ListStore, records: Sequence[Record]) -> bool:
    """Merge `records` into `store` by key, keeping existing row objects."""
    wanted = {record.key: record for record in records}
    changed = False
    for position in range(store.get_n_items() - 1, -1, -1):
        if store.get_item(position).record.key not in wanted:
            store.remove(position)
            changed = True
    present = {}
    for position in range(store.get_n_items()):
        row = store.get_item(position)
        present[row.record.key] = row
    for key, record in wanted.items():
        if key in present:
            changed = present[key].update(record) or changed
        else:
            store.append(_Row(record))
            changed = True
    return changed


def _rows(store: Gio.ListStore) -> Iterator[_Row]:
    for position in range(store.get_n_items()):
        row = store.get_item(position)
        yield row
        if row.children is not None:
            yield from _rows(row.children)


class RecordList(Gtk.Box):
    """A column view with checkboxes, per-row buttons and an empty state."""

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        columns: Sequence[str],
        empty: EmptyState,
        on_activate: Callable[[Record], None],
        on_delete: Callable[[Sequence[Record]], None],
        on_stop: Callable[[Sequence[Record]], None] | None = None,
        on_create: Callable[[], None] | None = None,
    ) -> None:
        """Build the list; data arrives through `set_records`."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._on_activate = on_activate
        self._on_delete = on_delete
        self._on_stop = on_stop
        self._store = Gio.ListStore(item_type=_Row)

        self._view = Gtk.ColumnView(single_click_activate=True, vexpand=True)
        self._view.append_column(self._check_column())
        data_columns = [self._data_column(index, title) for index, title in enumerate(columns)]
        for column in data_columns:
            self._view.append_column(column)
        self._view.append_column(self._action_column())
        self._view.sort_by_column(data_columns[0], Gtk.SortType.ASCENDING)
        tree = Gtk.TreeListModel.new(self._store, False, True, lambda row: row.children)
        sorter = Gtk.TreeListRowSorter.new(self._view.get_sorter())
        self._sorted = Gtk.SortListModel(model=tree, sorter=sorter)
        self._view.set_model(Gtk.NoSelection(model=self._sorted))
        self._view.connect("activate", self._activated)

        page = Adw.StatusPage(
            title=empty.title, description=empty.description, icon_name=empty.icon
        )
        if on_create is not None and empty.action:
            create = button(empty.action, on_create, "suggested-action")
            create.add_css_class("pill")
            create.set_halign(Gtk.Align.CENTER)
            page.set_child(create)
        spinner = Gtk.Spinner(spinning=True, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)

        self._stack = Gtk.Stack(vexpand=True)
        self._stack.add_named(spinner, "loading")
        self._stack.add_named(page, "empty")
        self._stack.add_named(Gtk.ScrolledWindow(child=self._view), "list")
        self.append(self._stack)

        self._selection_bar = Gtk.ActionBar(revealed=False)
        self._selection_label = Gtk.Label()
        self._selection_bar.pack_start(self._selection_label)
        self._selection_bar.pack_end(
            button("Delete", lambda: self._on_delete(self.checked()), "destructive-action")
        )
        if on_stop is not None:
            self._selection_bar.pack_end(button("Stop", self._stop_checked))
        self.append(self._selection_bar)

    def set_records(self, records: Sequence[Record]) -> None:
        """Show the latest state."""
        if _sync(self._store, records):
            sorter = self._view.get_sorter()
            sorter.changed(Gtk.SorterChange.DIFFERENT)
        self._stack.set_visible_child_name("list" if records else "empty")
        self._update_selection()

    def clear(self) -> None:
        """Forget everything, for example after a connection switch."""
        self._store.remove_all()
        self._stack.set_visible_child_name("loading")
        self._update_selection()

    def checked(self) -> tuple[Record, ...]:
        """Return the checked records, without duplicates from checked groups."""
        found = {}
        for row in _rows(self._store):
            if row.checked:
                record = row.record
                for item in record.children if record.children is not None else (record,):
                    found[item.key] = item
        return tuple(found.values())

    def _stop_checked(self) -> None:
        records = tuple(record for record in self.checked() if record.stoppable)
        if records and self._on_stop is not None:
            self._on_stop(records)

    def _update_selection(self) -> None:
        count = len(self.checked())
        self._selection_label.set_label(f"{count} selected")
        self._selection_bar.set_revealed(count > 0)

    def _activated(self, _: Gtk.ColumnView, position: int) -> None:
        row = self._sorted.get_item(position).get_item()
        if row.record.children is None:
            self._on_activate(row.record)

    @staticmethod
    def _bind(item: Gtk.ListItem, refresh: Callable[[_Row], None]) -> None:
        row = item.get_item().get_item()
        refresh(row)
        item.handler = (row, row.connect("changed", refresh))

    @staticmethod
    def _unbind(_: Gtk.SignalListItemFactory, item: Gtk.ListItem) -> None:
        row, handler = item.handler
        row.disconnect(handler)

    def _column(
        self,
        title: str,
        setup: Callable[[Gtk.ListItem], None],
        refresh: Callable[[Gtk.ListItem, _Row], None],
    ) -> Gtk.ColumnViewColumn:
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", lambda _, item: setup(item))
        factory.connect("bind", lambda _, item: self._bind(item, lambda row: refresh(item, row)))
        factory.connect("unbind", self._unbind)
        return Gtk.ColumnViewColumn(title=title, factory=factory)

    def _check_column(self) -> Gtk.ColumnViewColumn:
        def setup(item: Gtk.ListItem) -> None:
            check = Gtk.CheckButton(valign=Gtk.Align.CENTER)

            def toggled(widget: Gtk.CheckButton) -> None:
                row = item.get_item().get_item()
                if row.checked != widget.get_active():
                    row.checked = widget.get_active()
                    self._update_selection()

            check.connect("toggled", toggled)
            item.set_child(check)

        def refresh(item: Gtk.ListItem, row: _Row) -> None:
            check = item.get_child()
            check.set_active(row.checked)
            name = f"Select {row.record.cells[0].text}"
            check.update_property([Gtk.AccessibleProperty.LABEL], [name])

        return self._column("", setup, refresh)

    def _data_column(self, index: int, title: str) -> Gtk.ColumnViewColumn:
        def setup(item: Gtk.ListItem) -> None:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
            box.set_margin_top(6)
            box.set_margin_bottom(6)
            primary = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
            secondary = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
            secondary.add_css_class("caption")
            secondary.add_css_class("dim-label")
            box.append(primary)
            box.append(secondary)
            item.labels = (primary, secondary)
            if index == 0:
                primary.add_css_class("heading")
                item.expander = Gtk.TreeExpander(child=box)
                item.set_child(item.expander)
            else:
                item.set_child(box)

        def refresh(item: Gtk.ListItem, row: _Row) -> None:
            if index == 0:
                item.expander.set_list_row(item.get_item())
            cell = row.record.cells[index] if index < len(row.record.cells) else Cell("")
            primary, secondary = item.labels
            primary.set_label(cell.text)
            secondary.set_label(cell.detail)
            secondary.set_visible(bool(cell.detail))

        column = self._column(title, setup, refresh)
        column.set_expand(True)
        column.set_resizable(True)

        def compare(first: _Row, second: _Row, *_: object) -> int:
            one = first.record.cells[index].sort_key
            two = second.record.cells[index].sort_key
            return (one > two) - (one < two)

        column.set_sorter(Gtk.CustomSorter.new(compare))
        return column

    def _action_column(self) -> Gtk.ColumnViewColumn:
        def setup(item: Gtk.ListItem) -> None:
            box = Gtk.Box(halign=Gtk.Align.END)

            def records() -> tuple[Record, ...]:
                record = item.get_item().get_item().record
                return record.children if record.children is not None else (record,)

            stop = icon_button(
                "media-playback-stop-symbolic",
                "Stop",
                lambda: self._on_stop and self._on_stop(records()),
            )
            delete = icon_button(
                "user-trash-symbolic", "Delete", lambda: self._on_delete(records())
            )
            box.append(stop)
            box.append(delete)
            item.buttons = (stop, delete)
            item.set_child(box)

        def refresh(item: Gtk.ListItem, row: _Row) -> None:
            stop, delete = item.buttons
            stop.set_visible(self._on_stop is not None and row.record.stoppable)
            delete.set_visible(row.record.deletable)

        return self._column("", setup, refresh)
