"""Start and stop systemd units over D-Bus, letting Polkit ask the user.

The system bus call allows interactive authorization, so GNOME Shell shows
the Polkit dialog when the policy requires one; the application never sees a
password. See
https://www.freedesktop.org/software/systemd/man/latest/org.freedesktop.systemd1.html.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from docker_ui.runtime.base import (
    ContainerRuntimeError,
    NotFoundError,
    PermissionRequiredError,
)

_LOGGER = logging.getLogger(__name__)
_DENIED = ("AccessDenied", "NotAuthorized", "InteractiveAuthorizationRequired", "Cancelled")


class BusError(Exception):
    """A D-Bus call failed with the remote error `name`."""

    def __init__(self, name: str, message: str) -> None:
        """Keep the remote error name for classification."""
        super().__init__(message)
        self.name = name


# (on the user bus, manager method, unit name)
BusCall = Callable[[bool, str, str], None]


def call_systemd(user: bool, method: str, unit: str) -> None:
    """Call a ``org.freedesktop.systemd1.Manager`` method through Gio."""
    # Imported here so that the module loads without GTK installed.
    from gi.repository import Gio, GLib  # pylint: disable=import-outside-toplevel

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION if user else Gio.BusType.SYSTEM, None)
        bus.call_sync(
            "org.freedesktop.systemd1",
            "/org/freedesktop/systemd1",
            "org.freedesktop.systemd1.Manager",
            method,
            GLib.Variant("(ss)", (unit, "replace")),
            None,
            Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION,
            GLib.MAXINT32,  # the user may take any time to answer the dialog
            None,
        )
    except GLib.Error as error:
        name = Gio.DBusError.get_remote_error(error) or ""
        raise BusError(name, error.message) from error


class SystemdUnitController:
    """Start and stop units on the user or system manager."""

    def __init__(self, call: BusCall = call_systemd) -> None:
        """Use `call` to reach systemd; tests pass a stand-in."""
        self._call = call

    def start(self, unit: str, user: bool) -> None:
        """Start a unit.

        Raises:
            PermissionRequiredError: the user did not grant permission.
            NotFoundError: the unit does not exist.
            ContainerRuntimeError: systemd refused for another reason.
        """
        self._run("StartUnit", unit, user)

    def stop(self, unit: str, user: bool) -> None:
        """Stop a unit; raises like `start`."""
        self._run("StopUnit", unit, user)

    def _run(self, method: str, unit: str, user: bool) -> None:
        operation = f"{method} {unit}"
        try:
            self._call(user, method, unit)
        except BusError as error:
            if any(marker in error.name for marker in _DENIED):
                _LOGGER.info("Permission denied for %s", operation)
                raise PermissionRequiredError("Permission was not granted") from error
            if error.name.endswith("NoSuchUnit"):
                raise NotFoundError(str(error)) from error
            raise ContainerRuntimeError(str(error)) from error
        if not user:
            _LOGGER.info("Permission granted for %s", operation)
