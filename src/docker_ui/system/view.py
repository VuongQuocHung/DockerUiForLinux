"""The system tab: storage charts, live events and cleanup."""

from __future__ import annotations

import threading
from collections import deque

from docker_ui.runtime.base import Event, EventStream, PruneResult, UsageKind
from docker_ui.system.model import (
    EVENT_KINDS,
    GROUP_TITLES,
    PRUNE_LABELS,
    PruneGroup,
    matching,
    prune_choices,
)
from docker_ui.system.service import Overview
from docker_ui.ui.charts import ShareChart
from docker_ui.ui.context import AppContext
from docker_ui.ui.dialogs import confirm
from docker_ui.ui.formatting import human_size, human_time, plural
from docker_ui.ui.gtk import Adw, GLib, Gtk
from docker_ui.ui.widgets import icon_button, switch_row

_KEPT_EVENTS = 200
_ALL = "All types"


class SystemPage(Gtk.Box):  # pylint: disable=too-many-instance-attributes
    """Storage usage, loaded on demand, and the ``system events`` stream."""

    name = "system"
    title = "System"
    icon = "utilities-system-monitor-symbolic"

    def __init__(self, context: AppContext) -> None:
        """Build the sections; data arrives when the page is shown."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.context = context
        self.connection_id = ""
        self._loaded = False
        self._stream: EventStream | None = None
        self._listening = ""
        self._events: deque[Event] = deque(maxlen=_KEPT_EVENTS)
        self._has_build_cache = False

        self.header = Gtk.Box(spacing=6)
        self.header.append(icon_button("view-refresh-symbolic", "Refresh Storage", self.refresh))
        self.header.append(icon_button("edit-clear-all-symbolic", "Clean Up", self._confirm_prune))
        self._banner = Adw.Banner(use_markup=False)
        self.append(self._banner)
        self._page = Adw.PreferencesPage(vexpand=True)
        self.append(self._page)

        storage = Adw.PreferencesGroup(title="Storage")
        self._spinner = Gtk.Spinner()
        storage.set_header_suffix(self._spinner)
        self._by_group = ShareChart()
        self._by_use = ShareChart()
        storage.add(self._by_group)
        storage.add(self._by_use)
        self._page.add(storage)
        self._table = Adw.PreferencesGroup()
        self._page.add(self._table)
        self._rows: list[Adw.ActionRow] = []

        self._disk = Adw.PreferencesGroup(title="Disk", visible=False)
        self._disk_chart = ShareChart()
        self._disk.add(self._disk_chart)
        self._page.add(self._disk)

        events = Adw.PreferencesGroup(title="Events")
        self._filter = Gtk.DropDown.new_from_strings([_ALL, *EVENT_KINDS])
        self._filter.set_tooltip_text("Filter events by type")
        self._filter.update_property([Gtk.AccessibleProperty.LABEL], ["Event type"])
        self._filter.connect("notify::selected", lambda *_: self._render_events())
        events.set_header_suffix(self._filter)
        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._list.add_css_class("boxed-list")
        placeholder = Gtk.Label(label="Events appear here as they happen")
        placeholder.add_css_class("dim-label")
        placeholder.set_margin_top(18)
        placeholder.set_margin_bottom(18)
        self._list.set_placeholder(placeholder)
        events.add(self._list)
        self._page.add(events)
        self.connect("map", lambda _: self._shown())

    def create(self) -> None:
        """Do nothing: there is nothing to create here."""

    def set_connection(self, connection_id: str) -> None:
        """Show another connection, or nothing with an empty id."""
        if connection_id == self.connection_id:
            return
        self.connection_id = connection_id
        self._loaded = False
        self._stop_events()
        self._events.clear()
        self._render_events()
        self._banner.set_revealed(False)
        self._table.set_visible(False)
        self._disk.set_visible(False)
        self._by_group.set_segments((), human_size)
        self._by_use.set_segments((), human_size)
        if self.get_mapped():
            self._shown()

    def refresh(self) -> None:
        """Read the storage usage again, and resume events if they stopped."""
        connection_id = self.connection_id
        if not connection_id:
            return
        self._loaded = True
        self._listen()
        self._spinner.set_spinning(True)

        def done(overview: Overview) -> None:
            if connection_id == self.connection_id:
                self._spinner.set_spinning(False)
                self._banner.set_revealed(False)
                self._show(overview)

        def failed(error: Exception) -> None:
            if connection_id == self.connection_id:
                self._spinner.set_spinning(False)
                self._report(f"Could not read the storage usage: {error}")

        self.context.tasks.run(lambda: self.context.system.overview(connection_id), done, failed)

    def _shown(self) -> None:
        if self.connection_id and not self._loaded:
            self.refresh()

    def _report(self, message: str) -> None:
        self._banner.set_title(message)
        self._banner.set_revealed(True)

    def _show(self, overview: Overview) -> None:
        groups = overview.usage.groups
        self._has_build_cache = any(g.kind is UsageKind.BUILD_CACHE for g in groups)
        self._by_group.set_segments([(GROUP_TITLES[g.kind], g.size) for g in groups], human_size)
        reclaimable = sum(g.reclaimable for g in groups)
        used = max(sum(g.size for g in groups) - reclaimable, 0)
        self._by_use.set_segments([("In use", used), ("Reclaimable", reclaimable)], human_size)
        for row in self._rows:
            self._table.remove(row)
        self._rows = []
        for group in groups:
            row = Adw.ActionRow(
                title=GROUP_TITLES[group.kind],
                subtitle=f"{group.total} total · {group.active} in use",
            )
            value = Gtk.Label(
                label=f"{human_size(group.size)}\n{human_size(group.reclaimable)} reclaimable",
                justify=Gtk.Justification.RIGHT,
                xalign=1,
            )
            value.add_css_class("numeric")
            row.add_suffix(value)
            self._table.add(row)
            self._rows.append(row)
        self._table.set_visible(True)
        info = overview.info
        if info.disk_total and info.disk_used is not None:
            self._disk_chart.set_segments(
                [("Used", info.disk_used), ("Free", info.disk_total - info.disk_used)],
                human_size,
            )
            self._disk.set_visible(True)

    def _listen(self) -> None:
        connection_id = self.connection_id
        if self._listening == connection_id:
            return
        self._stop_events()
        self._listening = connection_id

        def read() -> None:
            try:
                stream = self.context.system.events(connection_id)
                GLib.idle_add(self._opened, connection_id, stream)
                for event in stream:
                    GLib.idle_add(self._received, connection_id, event)
                GLib.idle_add(self._ended, connection_id, "The event stream ended")
            except Exception as error:  # pylint: disable=broad-exception-caught
                GLib.idle_add(self._ended, connection_id, f"Events stopped: {error}")

        # A blocking stream would occupy a pool worker for good.
        threading.Thread(target=read, name="docker-ui-events", daemon=True).start()

    def _opened(self, connection_id: str, stream: EventStream) -> bool:
        if connection_id == self._listening and self._stream is None:
            self._stream = stream
        else:
            stream.close()
        return False

    def _received(self, connection_id: str, event: Event) -> bool:
        if connection_id == self._listening:
            self._events.appendleft(event)
            if matching([event], self._kind()):
                self._list.prepend(_event_row(event))
                extra = self._list.get_row_at_index(_KEPT_EVENTS)
                if extra is not None:
                    self._list.remove(extra)
        return False

    def _ended(self, connection_id: str, message: str) -> bool:
        if connection_id == self._listening:
            self._listening = ""
            self._stream = None
            self._report(message)
        return False

    def _stop_events(self) -> None:
        self._listening = ""
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.close()

    def _kind(self) -> str:
        index = self._filter.get_selected()
        return "" if index == 0 else EVENT_KINDS[index - 1]

    def _render_events(self) -> None:
        # ListBox.remove_all would drop the placeholder too.
        while (row := self._list.get_row_at_index(0)) is not None:
            self._list.remove(row)
        for event in matching(tuple(self._events), self._kind()):
            self._list.append(_event_row(event))

    def _confirm_prune(self) -> None:
        connection_id = self.connection_id
        choices = Adw.PreferencesGroup()
        switches: dict[PruneGroup, Adw.SwitchRow] = {}
        for group, selected in prune_choices(self._has_build_cache):
            title, subtitle = PRUNE_LABELS[group]
            switches[group] = switch_row(title, selected, subtitle)
            choices.add(switches[group])

        def report(result: PruneResult) -> None:
            self.context.notifier.notify(
                f"Deleted {plural(result.removed, 'item')}",
                f"{human_size(result.reclaimed)} freed",
            )
            self.refresh()

        def prune() -> None:
            selected = {group for group, row in switches.items() if row.get_active()}
            if not selected:
                return
            self.context.run(
                lambda: self.context.system.prune(connection_id, selected),
                "Clean up failed",
                done=report,
                label="clean up",
            )

        confirm(
            self,
            "Clean Up?",
            "Everything unused in the selected groups is deleted. This cannot be undone.",
            "Delete",
            prune,
            choices,
        )


def _event_row(event: Event) -> Adw.ActionRow:
    row = Adw.ActionRow(use_markup=False)
    row.set_title(f"{event.kind} · {event.action}")
    row.set_subtitle(event.name)
    moment = Gtk.Label(label=human_time(event.time))
    moment.add_css_class("caption")
    moment.add_css_class("dim-label")
    row.add_suffix(moment)
    return row
