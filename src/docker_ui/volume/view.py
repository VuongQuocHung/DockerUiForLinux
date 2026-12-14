"""The volume tab."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from docker_ui.pairs import parse_pairs
from docker_ui.runtime.base import PruneResult
from docker_ui.ui.context import AppContext
from docker_ui.ui.dialogs import FormDialog, PageDialog, confirm
from docker_ui.ui.formatting import human_size, human_time, plural, short_id
from docker_ui.ui.record_list import Cell, EmptyState, Record
from docker_ui.ui.resource_page import ResourcePage
from docker_ui.ui.widgets import (
    button,
    combo_row,
    entry_row,
    icon_button,
    open_file,
    save_file,
)
from docker_ui.volume.model import check_name
from docker_ui.volume.service import VolumeView

_ANONYMOUS_LENGTH = 64


class CreateDialog(FormDialog):
    """Create a volume."""

    def __init__(self, context: AppContext, connection_id: str) -> None:
        """Build the form."""
        super().__init__("Create Volume", "Create", self._create)
        self._context = context
        self._connection_id = connection_id
        main = self.group()
        self._name = entry_row("Name (optional)")
        self._driver = entry_row("Driver", "local")
        main.add(self._name)
        main.add(self._driver)
        advanced = self.collapsed("Labels and Driver Options")
        self._labels = entry_row("Labels (key=value …)")
        self._options = entry_row("Driver options (key=value …)")
        advanced.add_row(self._labels)
        advanced.add_row(self._options)

    def _create(self) -> None:
        name = check_name(self._name.get_text(), optional=True)
        driver = self._driver.get_text()
        labels = parse_pairs(self._labels.get_text())
        options = parse_pairs(self._options.get_text(), "option")
        connection_id = self._connection_id
        self._context.run(
            lambda: self._context.volumes.create(connection_id, name, driver, options, labels),
            "Could not create the volume",
            "Volume created",
        )


class CopyDialog(FormDialog):
    """Copy a volume to another connected runtime."""

    def __init__(self, context: AppContext, source_id: str, name: str) -> None:
        """Offer every connected runtime as the target."""
        super().__init__("Copy Volume", "Copy", self._copy)
        self._context = context
        self._source_id = source_id
        self._volume = name
        self._targets = [
            item
            for item in context.connections.connections()
            if context.connections.runtime(item.id) is not None
        ]
        group = self.group(
            "",
            "The content is exported to this computer and imported on the target. "
            "The volume is created there if needed; existing files with the same "
            "path are overwritten.",
        )
        self._target = combo_row("Target", [item.display_name for item in self._targets])
        others = [i for i, item in enumerate(self._targets) if item.id != source_id]
        if others:
            self._target.set_selected(others[0])
        self._name = entry_row("Name on the target", name)
        group.add(self._target)
        group.add(self._name)
        self.require(self._name)

    def _copy(self) -> None:
        target = self._targets[self._target.get_selected()]
        name = check_name(self._name.get_text())
        if target.id == self._source_id and name == self._volume:
            raise ValueError("Choose another target or name")
        self._context.run(
            lambda: self._context.volumes.copy(self._source_id, self._volume, target.id, name),
            f"Could not copy {self._volume}",
            f"Copied {self._volume} to {target.display_name}",
            label=f"copy volume {self._volume}",
        )


class VolumePage(ResourcePage):
    """Volumes of the selected connection."""

    name = "volume"
    title = "Volumes"
    icon = "drive-harddisk-symbolic"
    columns = ("Name", "Driver")
    empty = EmptyState(
        "No volumes",
        "Volumes keep data beyond the life of containers.",
        "drive-harddisk-symbolic",
        "Create Volume",
    )
    create_label = "Create Volume"

    def __init__(self, context: AppContext) -> None:
        """Add the prune button to the header."""
        super().__init__(context)
        self.header.append(
            icon_button("edit-clear-all-symbolic", "Delete Unused Volumes", self._prune)
        )

    def fetch(self, connection_id: str) -> Sequence[Record]:
        """Return one row per volume; anonymous names are shortened."""
        records = []
        for volume in self.context.volumes.list(connection_id):
            anonymous = len(volume.name) == _ANONYMOUS_LENGTH
            name = Cell(short_id(volume.name), "Anonymous") if anonymous else Cell(volume.name)
            records.append(Record(volume.name, (name, Cell(volume.driver))))
        return records

    def create(self) -> None:
        """Open the creation dialog."""
        CreateDialog(self.context, self.connection_id).present(self)

    def open_record(self, record: Record) -> None:
        """Load usage and users, then show the volume."""
        connection_id = self.connection_id
        self.context.run(
            lambda: self.context.volumes.view(connection_id, record.key),
            "Could not read the volume",
            done=lambda view: self._show(connection_id, view),
        )

    def delete_records(self, records: Sequence[Record]) -> None:
        """Delete after confirmation."""
        connection_id = self.connection_id
        names = [record.key for record in records]
        shown = ", ".join(record.cells[0].text for record in records)

        def delete() -> None:
            self.context.run(
                lambda: self.context.volumes.delete(connection_id, names),
                "Could not delete",
                "Volume deleted",
                done=lambda _: self.refresh(),
            )

        confirm(
            self,
            "Delete Volume?" if len(names) == 1 else f"Delete {len(names)} Volumes?",
            f"The data in {shown} is lost. This cannot be undone.",
            "Delete",
            delete,
        )

    def _prune(self) -> None:
        connection_id = self.connection_id

        def report(result: PruneResult) -> None:
            self.context.notifier.notify(
                f"Deleted {plural(result.removed, 'volume')}",
                f"{human_size(result.reclaimed)} freed",
            )
            self.refresh()

        def prune() -> None:
            self.context.run(
                lambda: self.context.volumes.prune(connection_id),
                "Could not delete unused volumes",
                done=report,
                label="prune volumes",
            )

        confirm(
            self,
            "Delete All Unused Volumes?",
            "Every volume that no container references is deleted with its data, not only "
            "one volume. This cannot be undone.",
            "Delete All",
            prune,
        )

    def _show(self, connection_id: str, view: VolumeView) -> None:
        detail = view.detail
        dialog = PageDialog(detail.name)

        def export(path: Path) -> None:
            self.context.run(
                lambda: self.context.volumes.export(connection_id, detail.name, path),
                f"Could not export {detail.name}",
                f"Exported to {path.name}",
                label=f"export volume {detail.name}",
            )

        def choose_import(path: Path) -> None:
            def run() -> None:
                self.context.run(
                    lambda: self.context.volumes.import_(connection_id, detail.name, path),
                    f"Could not import into {detail.name}",
                    f"Imported {path.name}",
                    label=f"import volume {detail.name}",
                )

            confirm(
                self,
                "Import into Volume?",
                f"The content of {path.name} is merged into {detail.name}. Files with the "
                "same path are overwritten; other files stay.",
                "Import",
                run,
            )

        def copy() -> None:
            dialog.close()
            CopyDialog(self.context, connection_id, detail.name).present(self)

        dialog.header.pack_start(
            button("Export", lambda: save_file(self, f"{detail.name}.tar", export))
        )
        dialog.header.pack_start(button("Import", lambda: open_file(self, choose_import)))
        dialog.header.pack_end(button("Copy", copy))
        usage = view.usage
        dialog.properties(
            "Volume",
            [
                ("Name", detail.name),
                ("Driver", detail.driver),
                ("Mount point", detail.mountpoint),
                ("Created", human_time(detail.created)),
                ("Scope", detail.scope),
                ("Size", "Unknown" if usage.size is None else human_size(usage.size)),
                (
                    "References",
                    "Unknown" if usage.references is None else str(usage.references),
                ),
                ("Used by", "\n".join(view.users)),
            ],
        )
        dialog.properties("Labels", detail.labels)
        dialog.properties("Driver Options", detail.options)
        dialog.present(self)
