"""Application keyboard shortcuts, see https://developer.gnome.org/hig/reference/keyboard.html."""

from __future__ import annotations

from docker_ui.ui.gtk import Gtk

ACCELERATORS = {
    "app.quit": ("<Control>q",),
    "window.close": ("<Control>w",),
    "win.preferences": ("<Control>comma",),
}


def set_shortcuts(application: Gtk.Application, enabled: bool = True) -> None:
    """Install the shortcuts, or remove them while a terminal needs the keys."""
    for action, keys in ACCELERATORS.items():
        application.set_accels_for_action(action, list(keys) if enabled else [])
