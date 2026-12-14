"""The container tab: flat or compose list, creation and details."""

from __future__ import annotations

import shlex
import time
from collections.abc import Callable, Sequence
from dataclasses import replace

from docker_ui.container.model import (
    RESTART_POLICIES,
    RateTracker,
    format_mount,
    format_port,
    group_by_project,
    parse_env,
    parse_mount,
    parse_port,
)
from docker_ui.pairs import parse_pairs
from docker_ui.polling import STATS_INTERVAL_SECONDS, PollJob
from docker_ui.runtime.base import (
    ContainerDetail,
    ContainerSpec,
    ContainerStats,
    ContainerSummary,
)
from docker_ui.ui.charts import LineChart
from docker_ui.ui.context import AppContext
from docker_ui.ui.dialogs import FormDialog, confirm
from docker_ui.ui.formatting import human_size, human_time, plural, short_id
from docker_ui.ui.gtk import Adw, GLib, Gtk
from docker_ui.ui.record_list import Cell, EmptyState, Record
from docker_ui.ui.resource_page import ResourcePage, is_on_screen
from docker_ui.ui.terminal import TerminalView
from docker_ui.ui.widgets import (
    ListEditor,
    button,
    combo_row,
    combo_value,
    entry_row,
    property_row,
    switch_row,
)

_MEGABYTE = 1024 * 1024
_DEFAULT_NETWORK = "Default"


def container_record(item: ContainerSummary) -> Record:
    """Return the list row of a container."""
    return Record(
        item.id,
        (Cell(item.name, short_id(item.id)), Cell(item.image), Cell(item.state)),
        stoppable=item.state in ("running", "paused", "restarting"),
    )


class CreateDialog(FormDialog):  # pylint: disable=too-many-instance-attributes
    """Create a container, optionally starting from the settings of another."""

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        context: AppContext,
        connection_id: str,
        images: Sequence[str],
        networks: Sequence[str],
        source: ContainerSpec | None = None,
    ) -> None:
        """Build the form. `source` preloads a clone."""
        title = "Clone Container" if source else "Create Container"
        super().__init__(title, "Create", self._create)
        self._context = context
        self._connection_id = connection_id
        spec = source or ContainerSpec("")
        choices = list(images)
        if spec.image and spec.image not in choices:
            choices.insert(0, spec.image)

        main = self.group()
        self._image = combo_row("Image", choices, spec.image)
        self._image.set_enable_search(True)
        self._image.set_expression(Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
        self._name = entry_row("Name (optional)", f"{spec.name}-copy" if source else "")
        self._network = combo_row(
            "Network", [_DEFAULT_NETWORK, *networks], spec.network or _DEFAULT_NETWORK
        )
        self._start = switch_row("Start after creating", True)
        for row in (self._image, self._name, self._network, self._start):
            main.add(row)

        self._env = ListEditor("Environment", "NAME=value", spec.env)
        self._ports = ListEditor(
            "Ports",
            "host:container/protocol, such as 8080:80",
            [format_port(p) for p in spec.ports],
        )
        self._mounts = ListEditor(
            "Volumes", "volume-or-path:/in/container[:ro]", [format_mount(m) for m in spec.mounts]
        )
        for editor in (self._env, self._ports, self._mounts):
            self.page.add(editor)

        advanced = self.collapsed("Advanced")
        self._command = entry_row("Command", shlex.join(spec.command))
        self._entrypoint = entry_row("Entrypoint", shlex.join(spec.entrypoint))
        self._user = entry_row("User", spec.user)
        self._working_dir = entry_row("Working directory", spec.working_dir)
        labels = shlex.join(f"{key}={value}" for key, value in spec.labels)
        self._labels = entry_row("Labels (key=value …)", labels)
        self._restart = combo_row("Restart policy", RESTART_POLICIES, spec.restart_policy or "no")
        self._memory = Adw.SpinRow.new_with_range(0, 1_048_576, 64)
        self._memory.set_title("Memory limit in MiB (0 for none)")
        self._memory.set_value(spec.memory / _MEGABYTE)
        self._cpus = Adw.SpinRow.new_with_range(0, 512, 0.5)
        self._cpus.set_digits(2)
        self._cpus.set_title("CPU limit (0 for none)")
        self._cpus.set_value(spec.cpus)
        self._tty = switch_row("Allocate a terminal", spec.tty)
        self._stdin = switch_row("Keep standard input open", spec.stdin_open)
        self._privileged = switch_row("Privileged", spec.privileged, "Full access to the host")
        for row in (
            self._command,
            self._entrypoint,
            self._user,
            self._working_dir,
            self._labels,
            self._restart,
            self._memory,
            self._cpus,
            self._tty,
            self._stdin,
            self._privileged,
        ):
            advanced.add_row(row)
        self.set_valid(bool(choices))
        if not choices:
            self.show_error("Pull an image first")

    def _spec(self) -> ContainerSpec:
        network = combo_value(self._network)
        restart = combo_value(self._restart)
        return ContainerSpec(
            image=combo_value(self._image),
            name=self._name.get_text().strip(),
            env=parse_env(self._env.values()),
            ports=tuple(parse_port(text) for text in self._ports.values()),
            mounts=tuple(parse_mount(text) for text in self._mounts.values()),
            network="" if network == _DEFAULT_NETWORK else network,
            command=tuple(shlex.split(self._command.get_text())),
            entrypoint=tuple(shlex.split(self._entrypoint.get_text())),
            user=self._user.get_text().strip(),
            working_dir=self._working_dir.get_text().strip(),
            labels=parse_pairs(self._labels.get_text()),
            restart_policy="" if restart == "no" else restart,
            privileged=self._privileged.get_active(),
            tty=self._tty.get_active(),
            stdin_open=self._stdin.get_active(),
            memory=int(self._memory.get_value()) * _MEGABYTE,
            cpus=self._cpus.get_value(),
        )

    def _create(self) -> None:
        spec = self._spec()
        start = self._start.get_active()
        connection_id = self._connection_id
        label = spec.name or spec.image
        self._context.run(
            lambda: self._context.containers.create(connection_id, spec, start),
            f"Could not create {label}",
            f"Created {label}",
        )


class StatisticsView(Adw.PreferencesPage):
    """Live charts of one container."""

    def __init__(self, context: AppContext, connection_id: str, container_id: str) -> None:
        """Poll every second while the page is on screen."""
        super().__init__()
        self._tracker = RateTracker()
        self._cpu = LineChart(["CPU"], lambda value: f"{value:.1f} %", minimum=10)
        self._memory = LineChart(["Memory"], human_size, minimum=_MEGABYTE)
        self._network = LineChart(["Received", "Sent"], _per_second, minimum=1000)
        self._disk = LineChart(["Read", "Written"], _per_second, minimum=1000)
        self._totals = property_row("Totals", "")
        for title, chart in (
            ("CPU", self._cpu),
            ("Memory", self._memory),
            ("Network I/O", self._network),
            ("Disk I/O", self._disk),
        ):
            group = Adw.PreferencesGroup(title=title)
            group.add(chart)
            self.add(group)
        totals = Adw.PreferencesGroup()
        totals.add(self._totals)
        self.add(totals)

        self._job: PollJob[ContainerStats] = PollJob(
            context.tasks,
            lambda: context.containers.stats(connection_id, container_id),
            self._apply,
            lambda error: self._totals.set_subtitle(f"Could not read statistics: {error}"),
            lambda: is_on_screen(self),
            "statistics",
        )
        self._timer = GLib.timeout_add_seconds(STATS_INTERVAL_SECONDS, self._job.tick)
        self.connect("map", lambda _: self._job.tick())

    def stop(self) -> None:
        """Remove the timer."""
        GLib.source_remove(self._timer)
        self._job.reset()

    def _apply(self, stats: ContainerStats) -> None:
        rates = self._tracker.update(stats, time.monotonic())
        self._cpu.add_sample([rates.cpu_percent])
        self._memory.add_sample([rates.memory_used])
        self._network.add_sample([rates.network_received, rates.network_sent])
        self._disk.add_sample([rates.block_read, rates.block_written])
        self._totals.set_subtitle(
            f"Memory limit {human_size(stats.memory_limit)} · "
            f"network {human_size(stats.network_received)} in, "
            f"{human_size(stats.network_sent)} out · "
            f"disk {human_size(stats.block_read)} read, "
            f"{human_size(stats.block_written)} written"
        )


def _per_second(value: float) -> str:
    return f"{human_size(value)}/s"


class ContainerDialog(Adw.Dialog):
    """Overview, statistics and terminal of one container."""

    def __init__(
        self,
        context: AppContext,
        connection_id: str,
        detail: ContainerDetail,
        clone: Callable[[ContainerDetail], None],
    ) -> None:
        """Build the tabs; the live ones stop when the dialog closes."""
        super().__init__(title=detail.name, content_width=720, content_height=640)
        stack = Adw.ViewStack()
        overview = self._overview(detail)
        stack.add_titled_with_icon(overview, "overview", "Overview", "view-list-symbolic")

        live = None
        if detail.state == "running":
            live = (
                StatisticsView(context, connection_id, detail.id),
                TerminalView(
                    context, lambda: context.containers.terminal(connection_id, detail.id)
                ),
            )
        self._add_live_tabs(stack, live)
        self.stack = stack

        header = Adw.HeaderBar(
            title_widget=Adw.ViewSwitcher(stack=stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        )

        def duplicate() -> None:
            self.close()
            clone(detail)

        header.pack_start(button("Clone", duplicate))
        view = Adw.ToolbarView(content=stack)
        view.add_top_bar(header)
        self.set_child(view)

    def _add_live_tabs(
        self, stack: Adw.ViewStack, live: tuple[StatisticsView, TerminalView] | None
    ) -> None:
        tabs = (
            ("statistics", "Statistics", "utilities-system-monitor-symbolic"),
            ("terminal", "Terminal", "utilities-terminal-symbolic"),
        )
        for index, (name, title, icon) in enumerate(tabs):
            page = live[index] if live else Adw.StatusPage(title="Container is not running")
            stack.add_titled_with_icon(page, name, title, icon)
        if live is None:
            return
        statistics, terminal = live

        def shown(*_: object) -> None:
            if stack.get_visible_child() is terminal:
                terminal.start()

        def closed(*_: object) -> None:
            statistics.stop()
            terminal.stop()

        stack.connect("notify::visible-child", shown)
        self.connect("closed", closed)

    @staticmethod
    def _overview(detail: ContainerDetail) -> Adw.PreferencesPage:
        spec = detail.spec
        state = detail.state
        if detail.health:
            state += f" ({detail.health})"
        if detail.state == "exited":
            state += f", exit code {detail.exit_code}"
        sections = (
            (
                "Container",
                [
                    ("Name", detail.name),
                    ("ID", detail.id),
                    ("Image", spec.image),
                    ("Image ID", detail.image_id),
                    ("State", state),
                    ("Created", human_time(detail.created)),
                    ("Started", human_time(detail.started)),
                    ("Compose project", detail.compose_project or ""),
                ],
            ),
            (
                "Process",
                [
                    ("Entrypoint", shlex.join(spec.entrypoint)),
                    ("Command", shlex.join(spec.command)),
                    ("User", spec.user),
                    ("Working directory", spec.working_dir),
                    ("Restart policy", spec.restart_policy or "no"),
                    ("Privileged", "Yes" if spec.privileged else "No"),
                ],
            ),
            (
                "Resources",
                [
                    ("Ports", "\n".join(map(format_port, spec.ports))),
                    ("Volumes", "\n".join(map(format_mount, spec.mounts))),
                    (
                        "Networks",
                        "\n".join(f"{n.name} {n.address}".strip() for n in detail.networks),
                    ),
                    ("Memory limit", human_size(spec.memory) if spec.memory else "None"),
                    ("CPU limit", f"{spec.cpus:g}" if spec.cpus else "None"),
                ],
            ),
            ("Environment", [tuple(item.partition("=")[::2]) for item in spec.env]),
            ("Labels", list(spec.labels)),
        )
        page = Adw.PreferencesPage()
        for title, values in sections:
            group = Adw.PreferencesGroup(title=title)
            for name, value in values:
                group.add(property_row(name, value))
            page.add(group)
        return page


class ContainerPage(ResourcePage):
    """Containers of the selected connection."""

    name = "container"
    title = "Containers"
    icon = "package-x-generic-symbolic"
    columns = ("Name", "Image", "State")
    empty = EmptyState(
        "No containers",
        "Create a container from an image.",
        "package-x-generic-symbolic",
        "Create Container",
    )
    create_label = "Create Container"
    can_stop = True

    def __init__(self, context: AppContext) -> None:
        """Add the compose mode switch to the header."""
        super().__init__(context)
        self._compose = Gtk.ToggleButton(label="Compose", valign=Gtk.Align.CENTER)
        self._compose.set_tooltip_text("Group containers by compose project")
        self._compose.connect("toggled", self._switch_mode)
        self.header.append(self._compose)
        self._names: dict[str, str] = {}

    def fetch(self, connection_id: str) -> Sequence[Record]:
        """Return flat rows, or projects with their containers."""
        containers = self.context.containers.list(connection_id)
        self._names = {item.id: item.name for item in containers}
        if not self._compose.get_active():
            return [container_record(item) for item in containers]
        groups, single = group_by_project(containers)
        records = [
            Record(
                f"project:{group.project}",
                (
                    Cell(group.project, plural(len(group.containers), "container")),
                    Cell(""),
                    Cell(f"{group.running} running"),
                ),
                stoppable=group.running > 0,
                children=tuple(map(container_record, group.containers)),
            )
            for group in groups
        ]
        return records + [container_record(item) for item in single]

    def create(self) -> None:
        """Open an empty creation dialog."""
        self._open_form(None)

    def open_record(self, record: Record) -> None:
        """Load and show one container."""
        connection_id = self.connection_id

        def show(detail: ContainerDetail) -> None:
            def clone(source: ContainerDetail) -> None:
                self._open_form(source.spec)

            ContainerDialog(self.context, connection_id, detail, clone).present(self)

        self.context.run(
            lambda: self.context.containers.detail(connection_id, record.key),
            "Could not read the container",
            done=show,
        )

    def stop_records(self, records: Sequence[Record]) -> None:
        """Stop after confirmation."""
        self._confirm("Stop", "is stopped", records, self.context.containers.stop)

    def delete_records(self, records: Sequence[Record]) -> None:
        """Delete after confirmation."""
        self._confirm(
            "Delete",
            "is deleted, stopping it first if it runs; volumes are kept",
            records,
            self.context.containers.delete,
        )

    def _confirm(
        self,
        verb: str,
        consequence: str,
        records: Sequence[Record],
        act: Callable[[str, Sequence[tuple[str, str]]], None],
    ) -> None:
        connection_id = self.connection_id
        targets = [(record.key, self._names.get(record.key, record.key)) for record in records]
        names = ", ".join(name for _, name in targets)
        noun = "Container" if len(targets) == 1 else f"{len(targets)} Containers"

        def run() -> None:
            self.context.run(
                lambda: act(connection_id, targets),
                f"Could not {verb.lower()}",
                done=lambda _: self.refresh(),
            )

        confirm(self, f"{verb} {noun}?", f"Each of {names} {consequence}.", verb, run)

    def _switch_mode(self, _: Gtk.ToggleButton) -> None:
        self.reload()

    def _open_form(self, source: ContainerSpec | None) -> None:
        connection_id = self.connection_id

        def load() -> tuple[list[str], list[str]]:
            images = self.context.images.list(connection_id)
            runtime = self.context.connections.require_runtime(connection_id)
            networks = [
                n.name for n in runtime.list_networks() if n.name not in ("bridge", "podman")
            ]
            return [tag for image in images for tag in image.tags], networks

        def show(choices: tuple[list[str], list[str]]) -> None:
            images, networks = choices
            spec = source
            if spec is not None and spec.network and spec.network not in networks:
                spec = replace(spec, network="")
            CreateDialog(self.context, connection_id, images, networks, spec).present(self)

        self.context.run(load, "Could not prepare the form", done=show)
