"""The one place that selects the GTK and library versions.

Views import GTK names from here, so ``gi.require_version`` always runs first.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Graphene, Gsk, Gtk, Pango  # noqa: E402  # pylint: disable=wrong-import-position

__all__ = ["Adw", "GLib", "GObject", "Gdk", "Gio", "Graphene", "Gsk", "Gtk", "Pango"]
