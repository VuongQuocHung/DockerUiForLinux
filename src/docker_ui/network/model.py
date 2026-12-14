"""Built-in networks, driver rules and input checks."""

from __future__ import annotations

import ipaddress
import re

from docker_ui.runtime.base import NetworkSpec, RuntimeKind, RuntimeMode

_BUILT_IN = {
    RuntimeKind.DOCKER: frozenset({"bridge", "host", "none"}),
    RuntimeKind.PODMAN: frozenset({"podman"}),
}
# Drivers that attach to a host interface.
PARENT_DRIVERS = ("macvlan", "ipvlan")
MODES = {
    "macvlan": ("bridge", "private", "vepa", "passthru"),
    "ipvlan": ("l2", "l3", "l3s"),
}
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]*$")
_MIN_MTU, _MAX_MTU = 68, 65535


def is_built_in(kind: RuntimeKind, name: str) -> bool:
    """Tell whether the engine owns the network, so it cannot be changed."""
    return name in _BUILT_IN[kind]


def allowed_drivers(
    drivers: tuple[str, ...], kind: RuntimeKind, mode: RuntimeMode
) -> tuple[str, ...]:
    """Drop drivers that cannot work: rootless Podman has no host interface."""
    if kind is RuntimeKind.PODMAN and mode is RuntimeMode.ROOTLESS:
        return tuple(driver for driver in drivers if driver not in PARENT_DRIVERS)
    return drivers


def check_address(text: str) -> str:
    """Return the stripped IP address.

    Raises:
        ValueError: the text is not an address.
    """
    try:
        return str(ipaddress.ip_address(text.strip()))
    except ValueError:
        raise ValueError(f"“{text.strip()}” is not an IP address") from None


def _block(text: str, what: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network:
    try:
        return ipaddress.ip_network(text)
    except ValueError:
        raise ValueError(f"Write the {what} as CIDR, such as 10.10.0.0/24") from None


def check_spec(spec: NetworkSpec) -> NetworkSpec:
    """Return `spec` if its fields agree with each other.

    Raises:
        ValueError: a field is invalid.
    """
    if not _NAME.match(spec.name):
        raise ValueError("A network name needs letters, digits, “_”, “.” or “-”")
    if (spec.gateway or spec.ip_range) and not spec.subnet:
        raise ValueError("A gateway or IP range needs a subnet")
    if spec.subnet:
        subnet = _block(spec.subnet, "subnet")
        if spec.gateway and ipaddress.ip_address(check_address(spec.gateway)) not in subnet:
            raise ValueError("The gateway must be inside the subnet")
        if spec.ip_range:
            block = _block(spec.ip_range, "IP range")
            inside = (
                block.version == subnet.version
                and block.network_address in subnet
                and block.broadcast_address in subnet
            )
            if not inside:
                raise ValueError("The IP range must be inside the subnet")
    _check_driver_options(spec)
    return spec


def _check_driver_options(spec: NetworkSpec) -> None:
    if spec.mtu and not _MIN_MTU <= spec.mtu <= _MAX_MTU:
        raise ValueError(f"The MTU must be between {_MIN_MTU} and {_MAX_MTU}")
    if (spec.parent or spec.mode) and spec.driver not in PARENT_DRIVERS:
        raise ValueError("A parent interface and mode apply to macvlan and ipvlan only")
    if spec.mode and spec.mode not in MODES[spec.driver]:
        raise ValueError(f"{spec.driver} has no mode “{spec.mode}”")
    if spec.attachable and spec.driver != "overlay":
        raise ValueError("Attachable applies to overlay networks only")
