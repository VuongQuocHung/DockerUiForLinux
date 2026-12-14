"""The registry tab."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from docker_ui.registry.model import Registry
from docker_ui.registry.secrets import SecretError
from docker_ui.ui.context import AppContext
from docker_ui.ui.dialogs import FormDialog, PageDialog, confirm
from docker_ui.ui.gtk import Adw
from docker_ui.ui.record_list import Cell, EmptyState, Record
from docker_ui.ui.resource_page import ResourcePage
from docker_ui.ui.widgets import button, entry_row, submit_on_enter


class RegistryForm(FormDialog):
    """Add a registry, or edit `existing` without showing its password."""

    def __init__(
        self,
        context: AppContext,
        connection_id: str,
        saved: Callable[[], None],
        existing: Registry | None = None,
    ) -> None:
        """Build the form."""
        title = "Edit Registry" if existing else "Add Registry"
        super().__init__(title, "Save" if existing else "Add", self._save)
        self._context = context
        self._connection_id = connection_id
        self._saved = saved
        self._existing = existing

        profile = self.group()
        self._name = entry_row("Name", existing.name if existing else "")
        self._address = entry_row(
            "Address (host or host:port)", existing.address if existing else "docker.io"
        )
        profile.add(self._name)
        profile.add(self._address)
        login = self.group("Sign In", "Leave empty for anonymous access")
        self._username = entry_row("User name", existing.username if existing else "")
        label = "New password or token (empty keeps it)" if existing else "Password or token"
        self._password = Adw.PasswordEntryRow(title=label)
        submit_on_enter(self._password)
        login.add(self._username)
        login.add(self._password)
        self.require(self._name, self._address)

    def _save(self) -> None:
        values = (
            self._name.get_text(),
            self._address.get_text(),
            self._username.get_text(),
            self._password.get_text(),
        )
        try:
            if self._existing is None:
                self._context.registries.add(self._connection_id, *values)
            else:
                self._context.registries.update(self._existing.id, *values)
        except SecretError as error:
            raise ValueError(str(error)) from error
        self._saved()


class RegistryPage(ResourcePage):
    """Registries configured on the selected connection."""

    name = "registry"
    title = "Registries"
    icon = "network-server-symbolic"
    columns = ("Name", "Address")
    empty = EmptyState(
        "No registries",
        "Add a registry to pull from it or to sign in.",
        "network-server-symbolic",
        "Add Registry",
    )
    create_label = "Add Registry"

    def fetch(self, connection_id: str) -> Sequence[Record]:
        """Return one row per registry."""
        return [
            Record(item.id, (Cell(item.name, item.username), Cell(item.address)))
            for item in self.context.registries.for_connection(connection_id)
        ]

    def create(self) -> None:
        """Open the add dialog."""
        RegistryForm(self.context, self.connection_id, self.refresh).present(self)

    def open_record(self, record: Record) -> None:
        """Show a registry with an edit button."""
        registry = self.context.registries.get(record.key)
        dialog = PageDialog(registry.name)

        def edit() -> None:
            dialog.close()
            RegistryForm(self.context, self.connection_id, self.refresh, registry).present(self)

        dialog.header.pack_start(button("Edit", edit))
        dialog.properties(
            "",
            [
                ("Name", registry.name),
                ("Address", registry.address),
                ("User name", registry.username),
                ("Password or token", "Stored in the keyring" if registry.username else ""),
            ],
        )
        dialog.present(self)

    def delete_records(self, records: Sequence[Record]) -> None:
        """Delete after confirmation."""
        names = ", ".join(record.cells[0].text for record in records)

        def delete() -> None:
            def work() -> None:
                for record in records:
                    self.context.registries.delete(record.key)

            self.context.run(work, "Could not delete the registry", done=lambda _: self.refresh())

        confirm(
            self,
            "Delete Registry?",
            f"{names} is removed from this connection, together with its saved password.",
            "Delete",
            delete,
        )
