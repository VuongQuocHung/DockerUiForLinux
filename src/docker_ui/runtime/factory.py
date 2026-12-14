"""Open a verified `ContainerRuntime` for an endpoint."""

from __future__ import annotations

from collections.abc import Callable

from docker.client import DockerClient
from docker.tls import TLSConfig
from podman import PodmanClient

from docker_ui.runtime import docker, podman
from docker_ui.runtime.base import (
    ContainerRuntime,
    Endpoint,
    RuntimeKind,
    TlsConfig,
    UnsupportedError,
)
from docker_ui.runtime.ssh_tunnel import open_ssh_tunnel

# Where Docker listens when an ssh:// URL has no path. Podman's socket depends on
# the remote user, so its URL must name it.
_DOCKER_REMOTE_SOCKET = "/var/run/docker.sock"


def connect(endpoint: Endpoint) -> ContainerRuntime:
    """Connect to a daemon and check that it answers.

    Blocks on network I/O, so call it off the GTK main thread. The caller
    owns the result and must `close` it.

    Raises:
        ContainerRuntimeError: the daemon cannot be used.
        ValueError: the endpoint is not usable.
    """
    if endpoint.runtime is RuntimeKind.PODMAN and endpoint.tls is not None:
        # podman-py ignores TLS settings; connecting would send plain text.
        raise UnsupportedError("The Podman SDK does not support TLS; use an ssh:// endpoint")

    url, on_close = endpoint.url, None
    if endpoint.scheme == "ssh":
        is_docker = endpoint.runtime is RuntimeKind.DOCKER
        tunnel = open_ssh_tunnel(
            url, endpoint.identity, _DOCKER_REMOTE_SOCKET if is_docker else None
        )
        url, on_close = tunnel.url, tunnel.close

    runtime: ContainerRuntime | None = None
    try:
        runtime = _build(endpoint, url, on_close)
        runtime.ping()
    except BaseException:
        if runtime is not None:
            runtime.close()
        elif on_close is not None:
            on_close()
        raise
    return runtime


def _build(endpoint: Endpoint, url: str, on_close: Callable[[], None] | None) -> ContainerRuntime:
    if endpoint.runtime is RuntimeKind.DOCKER:
        with docker.translate_errors():  # the constructor queries the API version
            tls = _tls_config(endpoint.tls) if endpoint.tls is not None else False
            return docker.DockerRuntime(DockerClient(base_url=url, tls=tls), on_close)
    with podman.translate_errors():
        return podman.PodmanRuntime(PodmanClient(base_url=url), on_close)


def _tls_config(tls: TlsConfig) -> TLSConfig:
    client_cert = None
    if tls.client_cert is not None and tls.client_key is not None:
        client_cert = (str(tls.client_cert), str(tls.client_key))
    return TLSConfig(
        client_cert=client_cert,
        ca_cert=str(tls.ca_cert) if tls.ca_cert is not None else None,
        verify=not tls.skip_verify,
    )
