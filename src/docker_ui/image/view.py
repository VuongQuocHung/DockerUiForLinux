"""The image tab: list, pull, details, tags, metadata and copy."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from docker_ui.image.model import (
    MetadataForm,
    display_reference,
    dockerfile,
    normalized,
    repository_and_tag,
)
from docker_ui.runtime.base import ImageDetail, ImageSummary
from docker_ui.ui.context import AppContext
from docker_ui.ui.dialogs import FormDialog, PageDialog, confirm
from docker_ui.ui.formatting import human_size, human_time, short_id
from docker_ui.ui.gtk import Adw, Gtk
from docker_ui.ui.record_list import Cell, EmptyState, Record
from docker_ui.ui.resource_page import ResourcePage
from docker_ui.ui.widgets import (
    ListEditor,
    button,
    combo_row,
    entry_row,
    icon_button,
    property_row,
)


def image_record(image: ImageSummary) -> Record:
    """Return the list row of an image."""
    if image.tags:
        detail = ", ".join(image.tags[1:]) or short_id(image.id)
        name = Cell(image.tags[0], detail)
    else:
        name = Cell("<none>", short_id(image.id))
    return Record(image.id, (name, Cell(human_size(image.size), order=image.size)))


class PullDialog(FormDialog):
    """Pull an image in the background."""

    def __init__(self, context: AppContext, connection_id: str) -> None:
        """Build the form; the registry choice appears only when it matters."""
        super().__init__("Pull Image", "Pull", self._pull)
        self._context = context
        self._connection_id = connection_id
        group = self.group("", "For example nginx:latest or ghcr.io/owner/app:1.0")
        self._reference = entry_row("Image")
        registries = context.registries.for_connection(connection_id)
        self._registry_ids = ["", *[item.id for item in registries]]
        options = ["Choose a registry", *[f"{r.name} ({r.address})" for r in registries]]
        self._registry = combo_row("Registry", options)
        self._registry.set_visible(False)
        group.add(self._reference)
        group.add(self._registry)
        self._reference.connect("changed", self._validate)
        self._registry.connect("notify::selected", self._validate)
        self._validate()

    def _registry_id(self) -> str:
        if not self._registry.get_visible():
            return ""
        return self._registry_ids[self._registry.get_selected()]

    def _validate(self, *_: object) -> None:
        text = self._reference.get_text().strip()
        self.show_error("")
        if not text:
            self.set_valid(False)
            return
        try:
            choices = self._context.images.registry_choices(self._connection_id, text)
            self._registry.set_visible(bool(choices))
            self._context.images.resolve_pull(self._connection_id, text, self._registry_id())
        except ValueError as error:
            self.set_valid(False)
            self.show_error(str(error))
        else:
            self.set_valid(True)

    def _pull(self) -> None:
        text = self._reference.get_text().strip()
        registry_id = self._registry_id()
        connection_id = self._connection_id
        self._context.run(
            lambda: self._context.images.pull(connection_id, text, registry_id),
            f"Could not pull {text}",
            f"Pulled {text}",
            label=f"pull image {text}",
        )


class TagDialog(FormDialog):
    """Add a tag to an image."""

    def __init__(self, context: AppContext, connection_id: str, reference: str) -> None:
        """Build the form."""
        super().__init__("Add Tag", "Add Tag", self._add)
        self._context = context
        self._connection_id = connection_id
        self._reference = reference
        group = self.group("", "The new tag points at the same image; no layers are copied.")
        self._tag = entry_row("repository:tag")
        group.add(self._tag)
        self.require(self._tag)

    def _add(self) -> None:
        text = self._tag.get_text().strip()
        repository_and_tag(text)
        self._context.run(
            lambda: self._context.images.add_tag(self._connection_id, self._reference, text),
            "Could not add the tag",
            f"Added tag {text}",
        )


class MetadataDialog(FormDialog):  # pylint: disable=too-many-instance-attributes
    """Create a new image with changed metadata on the same layers."""

    def __init__(self, context: AppContext, connection_id: str, detail: ImageDetail) -> None:
        """Fill the form with the current values."""
        super().__init__("Edit Metadata", "Create Image", self._build)
        self._context = context
        self._connection_id = connection_id
        self._detail = detail
        current = MetadataForm.of(detail.config)

        result = self.group(
            "New Image",
            "Image metadata cannot be changed in place. A new image is built on the "
            "current layers; the original stays until you delete it.",
        )
        self._tag = entry_row("New tag (repository:tag)")
        result.add(self._tag)

        process = self.group("Process")
        self._cmd = entry_row("Cmd", current.cmd)
        self._entrypoint = entry_row("Entrypoint", current.entrypoint)
        self._user = entry_row("User", current.user)
        self._working_dir = entry_row("Working directory", current.working_dir)
        for row in (self._cmd, self._entrypoint, self._user, self._working_dir):
            process.add(row)

        self._env = ListEditor("Environment", "NAME=value", current.env)
        self._labels = ListEditor("Labels", "name=value", current.labels)
        self._ports = ListEditor("Exposed Ports", "80/tcp", current.exposed_ports)
        self._volumes = ListEditor("Volumes", "Absolute path", current.volumes)
        for editor in (self._env, self._labels, self._ports, self._volumes):
            self.page.add(editor)

        other = self.group("Signals and Health")
        self._stop_signal = entry_row("Stop signal", current.stop_signal)
        self._health = entry_row("Health check command", current.healthcheck)
        self._interval = self._spin("Interval (seconds)", current.health_interval)
        self._timeout = self._spin("Timeout (seconds)", current.health_timeout)
        self._retries = self._spin("Retries", current.health_retries)
        for widget in (
            self._stop_signal,
            self._health,
            self._interval,
            self._timeout,
            self._retries,
        ):
            other.add(widget)
        self.require(self._tag)

    @staticmethod
    def _spin(title: str, value: int) -> Adw.SpinRow:
        row = Adw.SpinRow.new_with_range(0, 86400, 1)
        row.set_title(title)
        row.set_value(value)
        return row

    def _build(self) -> None:
        wanted = normalized(
            MetadataForm(
                labels=self._labels.values(),
                env=self._env.values(),
                cmd=self._cmd.get_text(),
                entrypoint=self._entrypoint.get_text(),
                user=self._user.get_text(),
                working_dir=self._working_dir.get_text(),
                exposed_ports=self._ports.values(),
                volumes=self._volumes.values(),
                stop_signal=self._stop_signal.get_text(),
                healthcheck=self._health.get_text(),
                health_interval=int(self._interval.get_value()),
                health_timeout=int(self._timeout.get_value()),
                health_retries=int(self._retries.get_value()),
            )
        )
        tag = self._tag.get_text().strip()
        repository_and_tag(tag)
        dockerfile("scratch", self._detail.config, wanted)  # reject invalid input now
        self._context.run(
            lambda: self._context.images.rebuild(self._connection_id, self._detail.id, wanted, tag),
            f"Could not create {tag}",
            f"Created {tag}",
            label=f"rebuild image {tag}",
        )


class CopyDialog(FormDialog):
    """Copy an image to another connected runtime."""

    def __init__(self, context: AppContext, source_id: str, reference: str) -> None:
        """Offer the other connected runtimes as targets."""
        super().__init__("Copy Image", "Copy", self._copy)
        self._context = context
        self._source_id = source_id
        self._reference = reference
        self._targets = [
            item
            for item in context.connections.connections()
            if item.id != source_id and context.connections.runtime(item.id) is not None
        ]
        group = self.group(
            "",
            "Neither engine API can send an image to another daemon directly, so it is "
            "saved to this computer and loaded on the target.",
        )
        self._target = combo_row("Target", [item.display_name for item in self._targets])
        method = combo_row("Method", ["Through this computer"])
        default = "" if reference.startswith("sha256:") or ":" not in reference else reference
        self._name = entry_row("Name on the target (repository:tag)", default)
        for row in (self._target, method, self._name):
            group.add(row)
        if not self._targets:
            self.show_error("Connect another runtime to copy the image to")
        self._name.connect("changed", lambda _: self._validate())
        self._validate()

    def _validate(self) -> None:
        self.set_valid(bool(self._targets and self._name.get_text().strip()))

    def _copy(self) -> None:
        name = self._name.get_text().strip()
        repository_and_tag(name)
        target = self._targets[self._target.get_selected()]
        self._context.run(
            lambda: self._context.images.copy(self._source_id, target.id, self._reference, name),
            f"Could not copy {name} to {target.display_name}",
            f"Copied {name} to {target.display_name}",
            label=f"copy image {name}",
        )


class ImagePage(ResourcePage):
    """Images of the selected connection."""

    name = "image"
    title = "Images"
    icon = "media-optical-symbolic"
    columns = ("Image", "Size")
    empty = EmptyState(
        "No images", "Pull an image from a registry.", "media-optical-symbolic", "Pull Image"
    )
    create_label = "Pull Image"

    def fetch(self, connection_id: str) -> Sequence[Record]:
        """Return one row per image."""
        return [image_record(image) for image in self.context.images.list(connection_id)]

    def create(self) -> None:
        """Open the pull dialog."""
        PullDialog(self.context, self.connection_id).present(self)

    def open_record(self, record: Record) -> None:
        """Load and show one image."""
        connection_id = self.connection_id
        self.context.run(
            lambda: self.context.images.detail(connection_id, record.key),
            "Could not read the image",
            done=lambda detail: self._show(connection_id, detail),
        )

    def delete_records(self, records: Sequence[Record]) -> None:
        """Delete after confirmation."""
        connection_id = self.connection_id
        ids = [record.key for record in records]
        names = ", ".join(record.cells[0].text for record in records)

        def delete() -> None:
            self.context.run(
                lambda: self.context.images.delete(connection_id, ids),
                "Could not delete",
                "Image deleted",
                done=lambda _: self.refresh(),
            )

        confirm(
            self,
            "Delete Image?" if len(ids) == 1 else f"Delete {len(ids)} Images?",
            f"{names} and all of its tags are removed. This cannot be undone.",
            "Delete",
            delete,
        )

    def _show(self, connection_id: str, detail: ImageDetail) -> None:
        reference = display_reference(detail.tags, detail.id)
        dialog = PageDialog(reference, width=640)

        def then(action: Gtk.Widget) -> None:
            dialog.close()
            action.present(self)

        dialog.header.pack_start(
            button(
                "Add Tag",
                lambda: then(TagDialog(self.context, connection_id, reference)),
            )
        )
        dialog.header.pack_start(
            button(
                "Edit Metadata",
                lambda: then(MetadataDialog(self.context, connection_id, detail)),
            )
        )
        dialog.header.pack_end(
            button("Copy", lambda: then(CopyDialog(self.context, connection_id, reference)))
        )
        dialog.properties(
            "Image",
            [
                ("ID", detail.id),
                ("Digests", "\n".join(detail.digests)),
                ("Architecture", detail.architecture),
                ("OS", detail.os),
                ("Variant", detail.variant),
                ("Created", human_time(detail.created)),
                ("Size", human_size(detail.size)),
            ],
        )
        self._tags(connection_id, dialog, detail)
        self._config(dialog, detail)
        dialog.present(self)

    def _tags(self, connection_id: str, dialog: PageDialog, detail: ImageDetail) -> None:
        group = dialog.group("Tags", "" if detail.tags else "This image has no tags.")
        for tag in detail.tags:
            row = property_row("Tag", tag)

            def remove(name: str = tag) -> None:
                dialog.close()
                self._remove_tag(connection_id, detail, name)

            row.add_suffix(icon_button("list-remove-symbolic", f"Remove {tag}", remove))
            group.add(row)

    def _remove_tag(self, connection_id: str, detail: ImageDetail, tag: str) -> None:
        images = self.context.images

        def refresh(_: object) -> None:
            self.refresh()

        def restore() -> None:
            self.context.run(
                lambda: images.add_tag(connection_id, detail.id, tag),
                f"Could not restore {tag}",
                f"Restored {tag}",
                done=refresh,
            )

        def remove(keep_image: bool, undo: Callable[[], None] | None = None) -> None:
            self.context.run(
                lambda: images.remove_tag(connection_id, detail.id, tag, keep_image),
                f"Could not remove {tag}",
                f"Removed {tag}",
                done=refresh,
                undo=undo,
            )

        if len(detail.tags) > 1:
            remove(True, restore)  # reversible: no question, an Undo button instead
            return
        confirm(
            self,
            "Delete Image?",
            f"{tag} is the last tag, so the image itself is deleted.",
            "Delete",
            lambda: remove(False),
        )

    @staticmethod
    def _config(dialog: PageDialog, detail: ImageDetail) -> None:
        config = detail.config
        probe = config.healthcheck
        dialog.properties(
            "Configuration",
            [
                ("Entrypoint", " ".join(config.entrypoint)),
                ("Cmd", " ".join(config.cmd)),
                ("User", config.user),
                ("Working directory", config.working_dir),
                ("Exposed ports", ", ".join(config.exposed_ports)),
                ("Volumes", "\n".join(config.volumes)),
                ("Stop signal", config.stop_signal),
                ("Health check", " ".join(probe.test) if probe else ""),
            ],
        )
        sections = (
            ("Labels", list(config.labels)),
            ("Environment", [tuple(item.split("=", 1)) for item in config.env if "=" in item]),
            ("Layers", [(f"Layer {i}", layer) for i, layer in enumerate(detail.layers, 1)]),
            (
                "History",
                [
                    (f"{human_time(step.created)} · {human_size(step.size)}", step.command)
                    for step in detail.history
                ],
            ),
        )
        for title, values in sections:
            expander = dialog.collapsed(title, f"{len(values)} entries")
            for name, value in values:
                expander.add_row(property_row(name, value))
