"""The settings dialog: three switches, applied at once."""

from __future__ import annotations

from collections.abc import Callable

from docker_ui.autostart import set_autostart
from docker_ui.ui.context import AppContext
from docker_ui.ui.gtk import Adw, Gtk
from docker_ui.ui.widgets import switch_row


def show_preferences(context: AppContext, parent: Gtk.Widget) -> None:
    """Open the preferences; there is no Apply button."""
    current = context.settings.settings
    dialog = Adw.PreferencesDialog(title="Preferences")
    page = Adw.PreferencesPage()
    group = Adw.PreferencesGroup()

    def add(title: str, subtitle: str, active: bool, change: Callable[[bool], None]) -> None:
        row = switch_row(title, active, subtitle)

        def toggled(*_: object) -> None:
            try:
                change(row.get_active())
            except OSError as error:
                dialog.add_toast(Adw.Toast(title=f"Could not save: {error}", use_markup=False))

        row.connect("notify::active", toggled)
        group.add(row)

    def run_in_background(value: bool) -> None:
        context.settings.update(run_in_background=value)

    def autostart(value: bool) -> None:
        set_autostart(value)
        context.settings.update(autostart=value)

    def notifications(value: bool) -> None:
        context.settings.update(notifications=value)

    add(
        "Keep Running When the Window Is Closed",
        "The top bar icon stays and background tasks continue",
        current.run_in_background,
        run_in_background,
    )
    add("Start at Login", "", current.autostart, autostart)
    add(
        "System Notifications",
        "For background tasks that finish while you are elsewhere",
        current.notifications,
        notifications,
    )
    page.add(group)
    dialog.add(page)
    dialog.present(parent)
