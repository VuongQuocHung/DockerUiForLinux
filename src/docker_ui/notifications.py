"""Report results as a toast or a GNOME notification, never both."""

from __future__ import annotations

import logging
from collections.abc import Callable

_LOGGER = logging.getLogger(__name__)


def send_system_notification(title: str, body: str) -> None:
    """Show a notification through ``org.freedesktop.Notifications``.

    Calling the service directly works without an installed ``.desktop`` file;
    see https://specifications.freedesktop.org/notification-spec/latest/.
    """
    # Imported here so that the module loads without GTK installed.
    from gi.repository import Gio, GLib  # pylint: disable=import-outside-toplevel

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync(
            "org.freedesktop.Notifications",
            "/org/freedesktop/Notifications",
            "org.freedesktop.Notifications",
            "Notify",
            GLib.Variant(
                "(susssasa{sv}i)",
                ("Docker UI", 0, "docker-ui", title, body, [], {}, -1),
            ),
            None,
            Gio.DBusCallFlags.NONE,
            5000,
            None,
        )
    except GLib.Error as error:
        _LOGGER.warning("Could not send a notification: %s", error.message)


class Notifier:
    """Route a result by where the user is.

    Inside the window it becomes a toast. Otherwise it becomes a system
    notification, unless the user turned notifications off.
    """

    def __init__(
        self,
        is_focused: Callable[[], bool],
        toast: Callable[..., None],
        notifications_enabled: Callable[[], bool],
        send: Callable[[str, str], None] = send_system_notification,
    ) -> None:
        """Wire the two channels and the conditions that choose between them."""
        self._is_focused = is_focused
        self._toast = toast
        self._enabled = notifications_enabled
        self._send = send

    def notify(self, title: str, body: str = "", undo: Callable[[], None] | None = None) -> None:
        """Report one event.

        Args:
            title: what happened.
            body: details.
            undo: reverses it; offered as a button on the toast.
        """
        if self._is_focused():
            message = f"{title}: {body}" if body else title
            if undo is None:
                self._toast(message)
            else:
                self._toast(message, undo)
        elif self._enabled():
            self._send(title, body)
