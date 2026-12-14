"""Find the Docker and Podman runtimes usable on this machine.

A runtime is usable when its API socket exists (it is running) or its systemd
unit is installed (the application can start it). Socket locations follow
https://docs.docker.com/engine/security/rootless/ and
https://docs.podman.io/en/latest/markdown/podman-system-service.1.html.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from docker_ui.runtime.base import RuntimeKind, RuntimeMode

_SYSTEM_UNIT_DIRS = (
    "etc/systemd/system",
    "run/systemd/system",
    "usr/lib/systemd/system",
    "lib/systemd/system",
)
_USER_UNIT_DIRS = ("etc/systemd/user", "usr/lib/systemd/user")


@dataclass(frozen=True, slots=True)
class DetectedRuntime:
    """A local runtime the application can offer a profile for.

    Attributes:
        kind: the engine.
        mode: rootless (user service) or rootful (system service).
        url: the ``unix://`` endpoint of its API socket.
        unit: the systemd unit that starts it, on the user bus when `mode`
            is rootless and on the system bus otherwise.
        running: whether the socket exists right now.
    """

    kind: RuntimeKind
    mode: RuntimeMode
    url: str
    unit: str
    running: bool


def detect_runtimes(
    environ: Mapping[str, str] | None = None,
    home: Path | None = None,
    root: Path = Path("/"),
) -> tuple[DetectedRuntime, ...]:
    """Return the local runtimes that are running or can be started.

    Args:
        environ: environment variables; defaults to the process environment.
        home: the user's home directory; defaults to the current one.
        root: the filesystem root; tests point it at a temporary tree.
    """
    environ = os.environ if environ is None else environ
    home = Path.home() if home is None else home
    unit_dirs = {
        RuntimeMode.ROOTFUL: [root / directory for directory in _SYSTEM_UNIT_DIRS],
        # Rootless Docker's setup tool installs its unit under the home directory.
        RuntimeMode.ROOTLESS: [root / directory for directory in _USER_UNIT_DIRS]
        + [home / ".config/systemd/user"],
    }

    detected: list[DetectedRuntime] = []
    for kind, mode, socket_path, unit in _candidates(environ, root):
        # os.path.exists is False, not an error, for a directory we cannot enter
        # such as /run/podman.
        running = os.path.exists(socket_path)
        # The podman-docker package links /run/docker.sock to Podman's socket.
        if kind is RuntimeKind.DOCKER and "podman" in os.path.realpath(socket_path):
            running = False
        installed = any(os.path.exists(directory / unit) for directory in unit_dirs[mode])
        if running or installed:
            detected.append(DetectedRuntime(kind, mode, f"unix://{socket_path}", unit, running))
    return tuple(detected)


def _candidates(
    environ: Mapping[str, str], root: Path
) -> list[tuple[RuntimeKind, RuntimeMode, Path, str]]:
    """List every socket and unit a local runtime may use."""
    docker, podman = RuntimeKind.DOCKER, RuntimeKind.PODMAN
    candidates = [
        (docker, RuntimeMode.ROOTFUL, root / "run/docker.sock", "docker.service"),
        (podman, RuntimeMode.ROOTFUL, root / "run/podman/podman.sock", "podman.socket"),
    ]
    runtime_dir = Path(environ.get("XDG_RUNTIME_DIR", ""))
    if runtime_dir.is_absolute():
        candidates += [
            (docker, RuntimeMode.ROOTLESS, runtime_dir / "docker.sock", "docker.service"),
            (podman, RuntimeMode.ROOTLESS, runtime_dir / "podman/podman.sock", "podman.socket"),
        ]
    return candidates
