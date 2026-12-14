"""Reach a remote daemon's socket through the system's ``ssh`` client.

The SDKs' own SSH transports are not used: podman-py disables host key
checking, and docker-py needs the paramiko library and takes no identity file.
Forwarding the socket with ``ssh -L`` keeps the user's normal host key
checking, keys, agent and ``~/.ssh/config``, and works for both engines. See
https://man.openbsd.org/ssh.1#L.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit

from docker_ui.bundle import system_environment
from docker_ui.runtime.base import RuntimeUnavailableError

_CONNECT_TIMEOUT_SECONDS = 30.0
_POLL_SECONDS = 0.05


def build_command(
    url: str, identity: Path | None, local_socket: Path, default_socket: str | None
) -> list[str]:
    """Return the ``ssh`` argument list that forwards a remote socket.

    Args:
        url: ``ssh://[user@]host[:port][/path/to/remote.sock]``.
        identity: private key to offer instead of the defaults.
        local_socket: where the forwarded socket appears on this machine.
        default_socket: remote socket used when the URL has no path.

    Raises:
        ValueError: the URL lacks a host or socket path, or a part of it
            could be mistaken for an ``ssh`` option.
    """
    parts = urlsplit(url)
    # urlsplit().hostname lowercases, which would break ~/.ssh/config aliases.
    host_port = parts.netloc.rpartition("@")[2]
    if host_port.startswith("["):
        host = host_port[1:].partition("]")[0]
    else:
        host = host_port.partition(":")[0]
    remote_socket = parts.path or default_socket
    if not host or host.startswith("-") or (parts.username or "").startswith("-"):
        raise ValueError("The SSH endpoint needs a valid host and user")
    if not remote_socket or ":" in remote_socket:
        raise ValueError("The SSH endpoint needs the path of the remote API socket")

    command = [
        "ssh",
        "-N",
        "-T",
        "-o",
        "BatchMode=yes",  # never prompt: there is no terminal to answer on
        "-o",
        "ExitOnForwardFailure=yes",
    ]
    if identity is not None:
        command += ["-i", str(identity), "-o", "IdentitiesOnly=yes"]
    if parts.port is not None:
        command += ["-p", str(parts.port)]
    if parts.username:
        command += ["-l", parts.username]
    return [*command, "-L", f"{local_socket}:{remote_socket}", "--", host]


class SshTunnel:
    """A running ``ssh`` process that forwards one socket."""

    def __init__(self, process: subprocess.Popen[bytes], directory: Path) -> None:
        """Take ownership of a started process and its temporary directory."""
        self._process = process
        self._directory = directory

    @property
    def url(self) -> str:
        """Return the local ``unix://`` endpoint of the tunnel."""
        return f"unix://{self._directory / 'api.sock'}"

    def close(self) -> None:
        """Stop ``ssh`` and remove the local socket."""
        self._process.terminate()
        try:
            self._process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()
        shutil.rmtree(self._directory, ignore_errors=True)


def open_ssh_tunnel(
    url: str,
    identity: Path | None = None,
    default_socket: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> SshTunnel:
    """Start a tunnel and wait until its local socket is ready.

    Raises:
        RuntimeUnavailableError: ``ssh`` is missing, failed or timed out.
        ValueError: the URL is not a usable SSH endpoint.
    """
    environ = os.environ if environ is None else environ
    if identity is not None:
        identity = identity.expanduser()
        if not identity.is_file():
            raise RuntimeUnavailableError(f"SSH identity file not found: {identity}")
    # A private (0700) directory; XDG_RUNTIME_DIR keeps the socket path short.
    directory = Path(
        tempfile.mkdtemp(prefix="docker-ui-ssh-", dir=environ.get("XDG_RUNTIME_DIR") or None)
    )
    try:
        command = build_command(url, identity, directory / "api.sock", default_socket)
        error_log = directory / "ssh.log"
        with error_log.open("wb") as errors:
            process = subprocess.Popen(  # pylint: disable=consider-using-with
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=errors,
                env=system_environment(environ),
            )
    except OSError as error:
        shutil.rmtree(directory, ignore_errors=True)
        raise RuntimeUnavailableError(f"Could not start ssh: {error}") from error
    except ValueError:
        shutil.rmtree(directory, ignore_errors=True)
        raise

    tunnel = SshTunnel(process, directory)
    deadline = time.monotonic() + _CONNECT_TIMEOUT_SECONDS
    while not (directory / "api.sock").exists():
        if process.poll() is not None or time.monotonic() > deadline:
            reason = error_log.read_text(encoding="utf-8", errors="replace").strip()
            tunnel.close()
            raise RuntimeUnavailableError(f"SSH connection failed: {reason or 'timed out'}")
        time.sleep(_POLL_SECONDS)
    return tunnel
