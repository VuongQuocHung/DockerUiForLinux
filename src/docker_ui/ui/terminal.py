"""A terminal widget connected to a `TerminalSession`.

Needs the GTK 4 build of VTE (``gir1.2-vte-3.91``); without it the widget
explains what to install.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from docker_ui.runtime.base import TerminalSession
from docker_ui.ui.context import AppContext
from docker_ui.ui.gtk import Adw, Gio, GLib, Gtk
from docker_ui.ui.shortcuts import set_shortcuts

_SIZE_CHECK_MS = 300


def _load_vte() -> Any:
    try:
        import gi  # pylint: disable=import-outside-toplevel

        gi.require_version("Vte", "3.91")
        from gi.repository import Vte  # pylint: disable=import-outside-toplevel
    except (ImportError, ValueError):
        return None
    return Vte


class TerminalView(Gtk.Box):
    """A shell that starts when `start` is called and ends with `stop`."""

    def __init__(self, context: AppContext, open_session: Callable[[], TerminalSession]) -> None:
        """Build the widget; `open_session` runs on a worker thread."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._context = context
        self._open_session = open_session
        self._session: TerminalSession | None = None
        self._started = False
        self._stopped = False
        self._size = (0, 0)
        # One thread keeps keystrokes in order without blocking the interface.
        self._writer = ThreadPoolExecutor(1, thread_name_prefix="docker-ui-tty")
        self._vte = _load_vte()
        self._terminal: Any = None

        if self._vte is None:
            self.append(
                Adw.StatusPage(
                    title="Terminal unavailable",
                    description="Install the VTE library for GTK 4 (gir1.2-vte-3.91).",
                    icon_name="utilities-terminal-symbolic",
                    vexpand=True,
                )
            )
            return
        self._terminal = self._vte.Terminal(vexpand=True, hexpand=True)
        self._terminal.update_property([Gtk.AccessibleProperty.LABEL], ["Container terminal"])
        self._terminal.connect("commit", self._typed)
        # Ctrl+W and Ctrl+Q belong to the shell while the terminal has focus.
        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda _: self._shortcuts(False))
        focus.connect("leave", lambda _: self._shortcuts(True))
        self._terminal.add_controller(focus)
        self.append(Gtk.ScrolledWindow(child=self._terminal))

    def start(self) -> None:
        """Open the shell, once."""
        if self._started or self._terminal is None:
            return
        self._started = True
        self._context.tasks.run(self._open_session, self._connected, self._failed)

    def stop(self) -> None:
        """End the session, if any."""
        self._stopped = True
        if self._terminal is not None:
            self._shortcuts(True)
        if self._session is not None:
            self._session.close()
        self._writer.shutdown(wait=False, cancel_futures=True)

    def _shortcuts(self, enabled: bool) -> None:
        application = Gio.Application.get_default()
        if isinstance(application, Gtk.Application):
            set_shortcuts(application, enabled)

    def _connected(self, session: TerminalSession) -> None:
        if self._stopped:
            session.close()
            return
        self._session = session
        threading.Thread(target=self._read, args=(session,), daemon=True).start()
        GLib.timeout_add(_SIZE_CHECK_MS, self._check_size)
        self._terminal.grab_focus()

    def _failed(self, error: Exception) -> None:
        self._show(f"Could not open a terminal: {error}\r\n".encode())

    def _read(self, session: TerminalSession) -> None:
        while data := session.read():
            GLib.idle_add(self._show, data)
        GLib.idle_add(self._show, b"\r\n[session ended]\r\n")

    def _show(self, data: bytes) -> bool:
        if not self._stopped:
            self._terminal.feed(data)
        return False

    def _typed(self, _: object, text: str, size: int) -> None:
        del size
        if self._session is not None and not self._stopped:
            self._writer.submit(self._session.write, text.encode())

    def _check_size(self) -> bool:
        if self._stopped or self._session is None:
            return False
        size = (self._terminal.get_row_count(), self._terminal.get_column_count())
        if size != self._size:
            self._size = size
            self._writer.submit(self._session.resize, *size)
        return True
