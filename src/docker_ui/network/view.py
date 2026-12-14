"""The network tab."""

from __future__ import annotations

import shlex
from collections.abc import Sequence

from docker_ui.network.model import MODES, PARENT_DRIVERS, check_address, check_spec
from docker_ui.network.service import NetworkView
from docker_ui.pairs import parse_pairs
from docker_ui.runtime.base import ContainerSummary, NetworkSpec, PruneResult
from docker_ui.ui.context import AppContext
from docker_ui.ui.dialogs import FormDialog, PageDialog, confirm
from docker_ui.ui.formatting import human_time, plural, short_id
from docker_ui.ui.gtk import Adw
from docker_ui.ui.record_list import Cell, EmptyState, Record
from docker_ui.ui.resource_page import ResourcePage
from docker_ui.ui.widgets import (
    ListEditor,
    button,
    combo_row,
    combo_value,
    entry_row,
    icon_button,
    property_row,
    switch_row,
)

_DEFAULT = "Default"


class CreateDialog(FormDialog):  # pylint: disable=too-many-instance-attributes
    """Create a network with one of the daemon's drivers."""

    def __init__(self, context: AppContext, connection_id: str, drivers: Sequence[str]) -> None:
        """Build the form; driver-specific rows follow the chosen driver."""
        super().__init__("Create Network", "Create", self._create)
        self._context = context
        self._connection_id = connection_id
        main = self.group()
        self._name = entry_row("Name")
        self._driver = combo_row("Driver", drivers, "bridge")
        self._subnet = entry_row("Subnet (CIDR, optional)")
        self._gateway = entry_row("Gateway (optional)")
        for row in (self._name, self._driver, self._subnet, self._gateway):
            main.add(row)

        advanced = self.collapsed("Advanced")
        self._range = entry_row("IP range for containers (CIDR)")
        self._internal = switch_row("Internal", False, "No access to outside networks")
        self._ipv6 = switch_row("IPv6", False)
        self._labels = entry_row("Labels (key=value …)")
        self._ipam = entry_row("IPAM driver")
        self._options = entry_row("Driver options (key=value …)")
        self._mtu = Adw.SpinRow.new_with_range(0, 65535, 1)
        self._mtu.set_title("MTU (0 for default)")
        self._parent = entry_row("Parent interface on the host")
        self._mode = combo_row("Mode", [_DEFAULT])
        self._attachable = switch_row("Attachable", False, "Containers can join manually")
        for row in (
            self._range,
            self._internal,
            self._ipv6,
            self._labels,
            self._ipam,
            self._options,
            self._mtu,
            self._parent,
            self._mode,
            self._attachable,
        ):
            advanced.add_row(row)
        self._driver.connect("notify::selected", lambda *_: self._follow_driver())
        self._follow_driver()
        self.require(self._name)

    def _follow_driver(self) -> None:
        driver = combo_value(self._driver)
        parented = driver in PARENT_DRIVERS
        self._parent.set_visible(parented)
        self._mode.set_visible(parented)
        self._attachable.set_visible(driver == "overlay")
        self._mode.get_model().splice(
            0, self._mode.get_model().get_n_items(), [_DEFAULT, *MODES.get(driver, ())]
        )
        self._mode.set_selected(0)

    def _create(self) -> None:
        driver = combo_value(self._driver)
        parented = driver in PARENT_DRIVERS
        mode = combo_value(self._mode)
        spec = check_spec(
            NetworkSpec(
                name=self._name.get_text().strip(),
                driver=driver,
                subnet=self._subnet.get_text().strip(),
                gateway=self._gateway.get_text().strip(),
                ip_range=self._range.get_text().strip(),
                internal=self._internal.get_active(),
                ipv6=self._ipv6.get_active(),
                labels=parse_pairs(self._labels.get_text()),
                ipam_driver=self._ipam.get_text().strip(),
                options=parse_pairs(self._options.get_text(), "option"),
                mtu=int(self._mtu.get_value()),
                parent=self._parent.get_text().strip() if parented else "",
                mode=mode if parented and mode != _DEFAULT else "",
                attachable=driver == "overlay" and self._attachable.get_active(),
            )
        )
        connection_id = self._connection_id
        self._context.run(
            lambda: self._context.networks.create(connection_id, spec),
            f"Could not create {spec.name}",
            f"Created {spec.name}",
        )


class ConnectDialog(FormDialog):
    """Attach a container to a network."""

    def __init__(
        self,
        context: AppContext,
        connection_id: str,
        network: str,
        containers: Sequence[ContainerSummary],
    ) -> None:
        """Offer the containers that are not attached yet."""
        super().__init__("Connect Container", "Connect", self._connect)
        self._context = context
        self._connection_id = connection_id
        self._network = network
        self._containers = tuple(containers)
        group = self.group()
        self._container = combo_row("Container", [item.name for item in containers])
        self._address = entry_row("IP address (optional, needs a set subnet)")
        self._aliases = entry_row("Network aliases (space separated)")
        for row in (self._container, self._address, self._aliases):
            group.add(row)
        self.set_valid(bool(containers))
        if not containers:
            self.show_error("Every container is already connected")

    def _connect(self) -> None:
        container = self._containers[self._container.get_selected()]
        address = self._address.get_text().strip()
        if address:
            check_address(address)
        aliases = tuple(shlex.split(self._aliases.get_text()))
        self._context.run(
            lambda: self._context.networks.connect(
                self._connection_id, self._network, container, address, aliases
            ),
            f"Could not connect {container.name}",
            f"Connected {container.name}",
        )


class DnsDialog(FormDialog):
    """Change the DNS servers of a Podman network."""

    def __init__(
        self, context: AppContext, connection_id: str, network: str, servers: Sequence[str]
    ) -> None:
        """List the current servers."""
        super().__init__("Edit DNS Servers", "Save", self._save)
        self._context = context
        self._connection_id = connection_id
        self._network = network
        self._servers = ListEditor("DNS Servers", "IP address", servers)
        self.page.add(self._servers)

    def _save(self) -> None:
        servers = tuple(check_address(item) for item in self._servers.values())
        self._context.run(
            lambda: self._context.networks.update_dns(self._connection_id, self._network, servers),
            f"Could not change {self._network}",
            "DNS servers saved",
        )


class NetworkPage(ResourcePage):
    """Networks of the selected connection."""

    name = "network"
    title = "Networks"
    icon = "network-wired-symbolic"
    columns = ("Name", "Driver")
    empty = EmptyState(
        "No networks",
        "Networks connect containers to each other.",
        "network-wired-symbolic",
        "Create Network",
    )
    create_label = "Create Network"

    def __init__(self, context: AppContext) -> None:
        """Add the prune button to the header."""
        super().__init__(context)
        self.header.append(
            icon_button("edit-clear-all-symbolic", "Delete Unused Networks", self._prune)
        )

    def fetch(self, connection_id: str) -> Sequence[Record]:
        """Return one row per network; built-in ones cannot be deleted."""
        records = []
        for network in self.context.networks.list(connection_id):
            built_in = self.context.networks.is_built_in(connection_id, network.name)
            detail = "Built in" if built_in else short_id(network.id)
            records.append(
                Record(
                    network.name,
                    (Cell(network.name, detail), Cell(network.driver)),
                    deletable=not built_in,
                )
            )
        return records

    def create(self) -> None:
        """Load the drivers, then open the creation dialog."""
        connection_id = self.connection_id
        self.context.run(
            lambda: self.context.networks.drivers(connection_id),
            "Could not read the network drivers",
            done=lambda drivers: CreateDialog(self.context, connection_id, drivers).present(self),
        )

    def open_record(self, record: Record) -> None:
        """Load and show one network."""
        connection_id = self.connection_id
        self.context.run(
            lambda: self.context.networks.view(connection_id, record.key),
            "Could not read the network",
            done=lambda view: self._show(connection_id, view),
        )

    def delete_records(self, records: Sequence[Record]) -> None:
        """Delete after confirmation."""
        connection_id = self.connection_id
        names = [record.key for record in records]

        def delete() -> None:
            self.context.run(
                lambda: self.context.networks.delete(connection_id, names),
                "Could not delete",
                "Network deleted",
                done=lambda _: self.refresh(),
            )

        confirm(
            self,
            "Delete Network?" if len(names) == 1 else f"Delete {len(names)} Networks?",
            f"{', '.join(names)} is removed. This cannot be undone.",
            "Delete",
            delete,
        )

    def _prune(self) -> None:
        connection_id = self.connection_id

        def report(result: PruneResult) -> None:
            self.context.notifier.notify(f"Deleted {plural(result.removed, 'network')}")
            self.refresh()

        def prune() -> None:
            self.context.run(
                lambda: self.context.networks.prune(connection_id),
                "Could not delete unused networks",
                done=report,
                label="prune networks",
            )

        confirm(
            self,
            "Delete All Unused Networks?",
            "Every network you created that no container is attached to is deleted, not "
            "only one network. Built-in networks stay.",
            "Delete All",
            prune,
        )

    def _show(self, connection_id: str, view: NetworkView) -> None:
        detail = view.detail
        dialog = PageDialog(detail.name)

        def connect() -> None:
            def show(containers: tuple[ContainerSummary, ...]) -> None:
                dialog.close()
                attached = {item.id for item in view.containers}
                free = [item for item in containers if item.id not in attached]
                ConnectDialog(self.context, connection_id, detail.name, free).present(self)

            self.context.run(
                lambda: self.context.containers.list(connection_id),
                "Could not list the containers",
                done=show,
            )

        def edit_dns() -> None:
            dialog.close()
            DnsDialog(self.context, connection_id, detail.name, detail.dns_servers).present(self)

        dialog.header.pack_start(button("Connect Container", connect))
        if view.dns_editable:
            dialog.header.pack_end(button("Edit DNS", edit_dns))
        values = [
            ("Name", detail.name),
            ("ID", detail.id),
            ("Driver", detail.driver),
            ("Scope", detail.scope),
            ("Created", human_time(detail.created)),
            ("Internal", "Yes" if detail.internal else "No"),
            ("IPv6", "Yes" if detail.ipv6 else "No"),
        ]
        for subnet in detail.subnets:
            values += [
                ("Subnet", subnet.subnet),
                ("Gateway", subnet.gateway),
                ("IP range", subnet.ip_range),
            ]
        if detail.dns_servers:
            values.append(("DNS servers", ", ".join(detail.dns_servers)))
        dialog.properties("Network", values)
        dialog.properties("Options", detail.options)
        dialog.properties("Labels", detail.labels)
        group = dialog.group("Containers", "" if view.containers else "None attached")
        for container in view.containers:
            row = property_row(container.name, container.state)

            def disconnect(item: ContainerSummary = container) -> None:
                dialog.close()
                self._disconnect(connection_id, detail.name, item)

            row.add_suffix(
                icon_button("list-remove-symbolic", f"Disconnect {container.name}", disconnect)
            )
            group.add(row)
        dialog.present(self)

    def _disconnect(self, connection_id: str, network: str, container: ContainerSummary) -> None:
        def run() -> None:
            self.context.run(
                lambda: self.context.networks.disconnect(connection_id, network, container),
                f"Could not disconnect {container.name}",
                f"Disconnected {container.name}",
            )

        confirm(
            self,
            "Disconnect Container?",
            f"{container.name} loses its connection to {network}.",
            "Disconnect",
            run,
        )
