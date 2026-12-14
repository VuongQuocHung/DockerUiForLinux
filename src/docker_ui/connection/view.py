"""Dialogs that add, edit, show and delete connection profiles."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from docker_ui.connection.model import Connection
from docker_ui.runtime.base import RuntimeInfo, RuntimeKind, RuntimeMode, TlsConfig
from docker_ui.ui.context import AppContext
from docker_ui.ui.dialogs import FormDialog, PageDialog, confirm
from docker_ui.ui.formatting import human_size
from docker_ui.ui.gtk import Gtk
from docker_ui.ui.widgets import combo_row, combo_value, entry_row, file_row, switch_row

_HINT = "unix:///path, tcp://host:port or ssh://user@host/path"


def _optional_path(text: str) -> Path | None:
    return Path(text.strip()) if text.strip() else None


class ConnectionForm(FormDialog):  # pylint: disable=too-many-instance-attributes
    """Add a profile, or edit `existing`."""

    def __init__(
        self,
        context: AppContext,
        saved: Callable[[str, bool], None],
        existing: Connection | None = None,
    ) -> None:
        """Build the form; `saved` receives the id and whether to connect."""
        verb = "Save" if existing else "Add"
        super().__init__("Edit Connection" if existing else "Add Connection", verb, self._save)
        self._context = context
        self._saved = saved
        self._existing = existing
        current = existing or Connection(
            RuntimeKind.DOCKER, RuntimeMode.ROOTFUL, "unix:///run/docker.sock", autostart=True
        )
        tls = current.tls or TlsConfig()

        identity = self.group()
        self._name = entry_row("Name (optional)", current.name)
        self._description = entry_row("Description (optional)", current.description)
        identity.add(self._name)
        identity.add(self._description)

        where = self.group("Runtime", _HINT)
        self._runtime = combo_row("Runtime", [k.value for k in RuntimeKind], current.runtime.value)
        self._mode = combo_row("Mode", [m.value for m in RuntimeMode], current.mode.value)
        self._endpoint = entry_row("Endpoint", current.endpoint)
        self._identity = file_row("SSH identity file (optional)", str(current.identity or ""))
        for row in (self._runtime, self._mode, self._endpoint, self._identity):
            where.add(row)

        secure = self.collapsed("TLS", "For tcp:// endpoints of Docker")
        self._tls = switch_row("Use TLS", current.tls is not None)
        self._ca = file_row("CA certificate", str(tls.ca_cert or ""))
        self._cert = file_row("Client certificate", str(tls.client_cert or ""))
        self._key = file_row("Client key", str(tls.client_key or ""))
        self._skip = switch_row("Skip certificate verification", tls.skip_verify)
        for row in (self._tls, self._ca, self._cert, self._key, self._skip):
            secure.add_row(row)

        behaviour = self.group()
        self._autostart = switch_row(
            "Allow starting the runtime", current.autostart, "Local runtimes only"
        )
        self._autoconnect = switch_row("Connect automatically", current.autoconnect)
        self._enabled = switch_row("Enabled", current.enabled)
        self._connect_now = switch_row("Connect after adding", True)
        behaviour.add(self._autostart)
        behaviour.add(self._autoconnect)
        behaviour.add(self._enabled)
        if existing is None:
            behaviour.add(self._connect_now)

        for entry in (self._endpoint, self._identity, self._ca, self._cert, self._key):
            entry.connect("changed", self._validate)
        self._tls.connect("notify::active", self._validate)
        self._validate()

    def _build(self) -> Connection:
        tls = None
        if self._tls.get_active():
            tls = TlsConfig(
                _optional_path(self._ca.get_text()),
                _optional_path(self._cert.get_text()),
                _optional_path(self._key.get_text()),
                self._skip.get_active(),
            )
        connection = Connection(
            runtime=RuntimeKind(combo_value(self._runtime)),
            mode=RuntimeMode(combo_value(self._mode)),
            endpoint=self._endpoint.get_text().strip(),
            name=self._name.get_text().strip(),
            description=self._description.get_text().strip(),
            tls=tls,
            identity=_optional_path(self._identity.get_text()),
            autostart=self._autostart.get_active(),
            autoconnect=self._autoconnect.get_active(),
            enabled=self._enabled.get_active(),
        )
        if self._existing is not None:
            connection = replace(connection, id=self._existing.id)
        return connection

    def _validate(self, *_: object) -> None:
        try:
            self._build()
        except ValueError as error:
            self.set_valid(False)
            self.show_error(str(error))
        else:
            self.set_valid(True)
            self.show_error("")

    def _save(self) -> None:
        connection = self._build()
        if self._existing is None:
            self._context.connections.add(connection)
        else:
            self._context.connections.update(connection)
        connect = self._existing is None and self._connect_now.get_active()
        self._saved(connection.id, connect)


def show_connection(context: AppContext, parent: Gtk.Widget, connection: Connection) -> None:
    """Open the read-only details, adding daemon ``info`` when connected."""
    dialog = PageDialog(connection.display_name)
    tls = connection.tls
    values = [
        ("Name", connection.display_name),
        ("Description", connection.description),
        ("ID", connection.id),
        ("Runtime", connection.runtime.value),
        ("Mode", connection.mode.value),
        ("Endpoint", connection.endpoint),
        ("TLS", "On" if tls else "Off"),
    ]
    if tls:
        values += [
            ("CA certificate", str(tls.ca_cert or "")),
            ("Client certificate", str(tls.client_cert or "")),
            ("Client key", "Set" if tls.client_key else ""),
            ("Skip verification", "Yes" if tls.skip_verify else "No"),
        ]
    values += [
        ("SSH identity file", str(connection.identity or "")),
        ("Allow starting the runtime", "Yes" if connection.autostart else "No"),
        ("Connect automatically", "Yes" if connection.autoconnect else "No"),
        ("Enabled", "Yes" if connection.enabled else "No"),
    ]
    dialog.properties("Profile", values)
    dialog.present(parent)
    if context.connections.runtime(connection.id) is None:
        return

    def show_info(info: RuntimeInfo) -> None:
        rows = [
            ("Server version", info.server_version),
            ("Operating system", info.operating_system),
            ("Architecture", info.architecture),
            ("Rootless", "Yes" if info.rootless else "No"),
        ]
        if info.disk_total is not None:
            rows.append(("Storage capacity", human_size(info.disk_total)))
        dialog.properties("Runtime", rows)

    context.run(
        lambda: context.connections.info(connection.id),
        "Could not read runtime information",
        done=show_info,
    )


def confirm_delete_connection(
    context: AppContext, parent: Gtk.Widget, connection: Connection, deleted: Callable[[], None]
) -> None:
    """Delete a profile after confirmation."""

    def delete() -> None:
        context.registries.forget_connection(connection.id)
        context.connections.delete(connection.id)
        deleted()

    confirm(
        parent,
        f"Delete “{connection.display_name}”?",
        "The profile is removed from this application. Resources on the daemon are not touched.",
        "Delete",
        delete,
    )
