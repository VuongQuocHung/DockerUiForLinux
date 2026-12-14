"""The base of a resource tab: a polled list of the selected connection."""

from __future__ import annotations

from collections.abc import Sequence

from docker_ui.polling import LIST_INTERVAL_SECONDS, PollJob
from docker_ui.ui.context import AppContext
from docker_ui.ui.gtk import Adw, GLib, Gtk
from docker_ui.ui.record_list import EmptyState, Record, RecordList
from docker_ui.ui.widgets import icon_button


def is_on_screen(widget: Gtk.Widget) -> bool:
    """Tell whether the user can currently see `widget`."""
    if not widget.get_mapped():
        return False
    window = widget.get_root()
    return not (window is not None and getattr(window.props, "suspended", False))


class ResourcePage(Gtk.Box):
    """Template for a list tab.

    Subclasses set the class attributes and implement `fetch`, `open_record`,
    `delete_records` and, where they apply, `create` and `stop_records`.
    """

    name = ""
    title = ""
    icon = ""
    columns: tuple[str, ...] = ()
    empty = EmptyState("", "", "")
    create_label = ""
    can_stop = False

    def __init__(self, context: AppContext) -> None:
        """Build the list and start the poll timer."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.context = context
        self.connection_id = ""
        self.header = Gtk.Box(spacing=6)
        if self.create_label:
            self.header.append(icon_button("list-add-symbolic", self.create_label, self.create))
        self._banner = Adw.Banner()
        self.append(self._banner)
        self.records = RecordList(
            self.columns,
            self.empty,
            self.open_record,
            self.delete_records,
            self.stop_records if self.can_stop else None,
            self.create if self.create_label else None,
        )
        self.append(self.records)
        self._job: PollJob[tuple[str, tuple[Record, ...]]] = PollJob(
            context.tasks,
            self._fetch_for_connection,
            self._apply,
            self._failed,
            lambda: bool(self.connection_id) and is_on_screen(self),
            self.name,
        )
        GLib.timeout_add_seconds(LIST_INTERVAL_SECONDS, self._job.tick)
        self.connect("map", lambda _: self.refresh())

    def set_connection(self, connection_id: str) -> None:
        """Show another connection, or nothing with an empty id."""
        if connection_id == self.connection_id:
            return
        self.connection_id = connection_id
        self._job.reset()
        self._banner.set_revealed(False)
        self.records.clear()
        self.refresh()

    def refresh(self) -> None:
        """Poll now instead of waiting for the next tick."""
        self._job.tick()

    def reload(self) -> None:
        """Forget the rows and the request in flight, then poll."""
        self._job.reset()
        self.records.clear()
        self.refresh()

    def fetch(self, connection_id: str) -> Sequence[Record]:
        """Return the rows. Runs on a worker thread."""
        raise NotImplementedError

    def open_record(self, record: Record) -> None:
        """Show the details of a row."""
        raise NotImplementedError

    def delete_records(self, records: Sequence[Record]) -> None:
        """Confirm, then delete."""
        raise NotImplementedError

    def stop_records(self, records: Sequence[Record]) -> None:
        """Confirm, then stop. Only pages with `can_stop` override this."""
        del records

    def create(self) -> None:
        """Open the creation dialog. Only pages with `create_label` override this."""

    def _fetch_for_connection(self) -> tuple[str, tuple[Record, ...]]:
        connection_id = self.connection_id
        return connection_id, tuple(self.fetch(connection_id))

    def _apply(self, result: tuple[str, tuple[Record, ...]]) -> None:
        connection_id, records = result
        if connection_id != self.connection_id:
            return
        self._banner.set_revealed(False)
        self.records.set_records(records)

    def _failed(self, error: Exception) -> None:
        # The last good rows stay on screen.
        self._banner.set_use_markup(False)
        self._banner.set_title(f"Could not refresh: {error}")
        self._banner.set_revealed(True)
