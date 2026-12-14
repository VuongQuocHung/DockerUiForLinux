"""Image references and the Dockerfile of a metadata rebuild."""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass, replace

from docker_ui.runtime.base import Healthcheck, ImageConfig

_HOST = re.compile(r"^(localhost|[\w\-]+(\.[\w\-]+)+|[\w\-.]+:\d+|\[[0-9A-Fa-f:]+\](:\d+)?)$")
_PATH = re.compile(r"^[a-z0-9]+([._\-]+[a-z0-9]+)*(/[a-z0-9]+([._\-]+[a-z0-9]+)*)*$")
_TAG = re.compile(r"^\w[\w.\-]{0,127}$")
_DIGEST = re.compile(r"^[a-z0-9]+:[a-f0-9]{32,}$")
_ENV_NAME = re.compile(r"^[^\s=]+$")
_PORT = re.compile(r"^\d{1,5}(-\d{1,5})?(/(tcp|udp|sctp))?$")


@dataclass(frozen=True)
class Reference:
    """``[host/]path[:tag|@digest]``."""

    host: str
    path: str
    tag: str = ""
    digest: str = ""

    @property
    def repository(self) -> str:
        """Return the host and path."""
        return f"{self.host}/{self.path}" if self.host else self.path

    def full(self, default_host: str = "") -> str:
        """Return the reference with a host and a tag or digest."""
        host = self.host or default_host
        repository = f"{host}/{self.path}" if host else self.path
        if self.digest:
            return f"{repository}@{self.digest}"
        return f"{repository}:{self.tag or 'latest'}"


def parse_reference(text: str) -> Reference:
    """Split an image reference as the engines do.

    The first component is a registry host when it contains a dot or a port,
    or is ``localhost``; see
    https://docs.docker.com/reference/cli/docker/image/tag/.

    Raises:
        ValueError: the text is not a valid reference.
    """
    invalid = ValueError(f"“{text.strip()}” is not a valid image reference")
    rest, _, digest = text.strip().partition("@")
    if digest and not _DIGEST.match(digest):
        raise invalid
    host = ""
    first, slash, remainder = rest.partition("/")
    if slash and _HOST.match(first):
        host, rest = first, remainder
    path, colon, tag = rest.partition(":")
    if (colon and not _TAG.match(tag)) or not _PATH.match(path):
        raise invalid
    return Reference(host, path, tag, digest)


def repository_and_tag(text: str) -> tuple[str, str]:
    """Return the parts of a new tag, defaulting to ``latest``.

    Raises:
        ValueError: the text is invalid or names a digest.
    """
    reference = parse_reference(text)
    if reference.digest:
        raise ValueError("A tag cannot name a digest")
    return reference.repository, reference.tag or "latest"


def display_reference(tags: tuple[str, ...], image_id: str) -> str:
    """Return the first tag, or the ID of an untagged image."""
    return tags[0] if tags else image_id


@dataclass(frozen=True)
class MetadataForm:  # pylint: disable=too-many-instance-attributes
    """The editable metadata as the texts a user types."""

    labels: tuple[str, ...] = ()
    env: tuple[str, ...] = ()
    cmd: str = ""
    entrypoint: str = ""
    user: str = ""
    working_dir: str = ""
    exposed_ports: tuple[str, ...] = ()
    volumes: tuple[str, ...] = ()
    stop_signal: str = ""
    healthcheck: str = ""
    health_interval: int = 0
    health_timeout: int = 0
    health_retries: int = 0

    @classmethod
    def of(cls, config: ImageConfig) -> MetadataForm:
        """Show the current metadata."""
        probe = config.healthcheck or Healthcheck(("CMD-SHELL", ""))
        command = probe.test[1:]
        return cls(
            labels=tuple(f"{key}={value}" for key, value in config.labels),
            env=config.env,
            cmd=shlex.join(config.cmd),
            entrypoint=shlex.join(config.entrypoint),
            user=config.user,
            working_dir=config.working_dir,
            exposed_ports=config.exposed_ports,
            volumes=config.volumes,
            stop_signal=config.stop_signal,
            healthcheck=command[0] if probe.test[0] == "CMD-SHELL" else shlex.join(command),
            health_interval=probe.interval,
            health_timeout=probe.timeout,
            health_retries=probe.retries,
        )


def dockerfile(source: str, current: ImageConfig, wanted: MetadataForm) -> str:
    """Return ``FROM source`` plus one instruction per changed field.

    A new layer can add or override metadata but cannot take away a label,
    variable, port, volume or stop signal that the image already has.

    Raises:
        ValueError: nothing changed, a value is invalid, or something was removed.
    """
    before = MetadataForm.of(current)
    lines = []
    lines += _pairs("LABEL", "label", before.labels, wanted.labels)
    lines += _pairs("ENV", "variable", before.env, wanted.env)
    if wanted.user != before.user:
        lines.append(f"USER {_word(wanted.user, 'user')}")
    if wanted.working_dir != before.working_dir:
        lines.append(f"WORKDIR {_word(wanted.working_dir, 'working directory')}")
    lines += _ports(before.exposed_ports, wanted.exposed_ports)
    lines += _volumes(before.volumes, wanted.volumes)
    if wanted.stop_signal != before.stop_signal:
        lines.append(f"STOPSIGNAL {_word(wanted.stop_signal, 'stop signal')}")
    lines += _health(before, wanted)
    command_changed = wanted.cmd != before.cmd
    if wanted.entrypoint != before.entrypoint:
        lines.append(f"ENTRYPOINT {_exec_form(wanted.entrypoint)}")
        command_changed = True  # setting ENTRYPOINT clears the inherited CMD
    if command_changed:
        lines.append(f"CMD {_exec_form(wanted.cmd)}")
    if not lines:
        raise ValueError("Nothing was changed")
    return "\n".join([f"FROM {source}", *lines, ""])


def _single_line(value: str) -> str:
    if "\n" in value or "\r" in value:
        raise ValueError("Values must be on one line")
    return value


def _quote(value: str) -> str:
    """Quote for LABEL and ENV, which expand ``$`` variables."""
    escaped = _single_line(value).replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")
    return f'"{escaped}"'


def _word(value: str, what: str) -> str:
    if not value:
        raise ValueError(f"The {what} cannot be removed; set another value")
    if any(char.isspace() for char in value):
        raise ValueError(f"The {what} must not contain spaces")
    return value.replace("$", "\\$")


def _pairs(
    instruction: str, what: str, before: tuple[str, ...], wanted: tuple[str, ...]
) -> list[str]:
    old = dict(item.split("=", 1) for item in before if "=" in item)
    new = {}
    for item in wanted:
        key, equals, value = item.partition("=")
        if not equals or not _ENV_NAME.match(key):
            raise ValueError(f"Write each {what} as name=value")
        new[key] = value
    removed = sorted(set(old) - set(new))
    if removed:
        raise ValueError(f"The {what} {removed[0]} cannot be removed; set an empty value")
    quoted = _quote if instruction == "LABEL" else str
    return [
        f"{instruction} {quoted(key)}={_quote(value)}"
        for key, value in new.items()
        if old.get(key) != value
    ]


def _ports(before: tuple[str, ...], wanted: tuple[str, ...]) -> list[str]:
    for port in wanted:
        if not _PORT.match(port):
            raise ValueError(f"“{port}” is not a port such as 80/tcp")
    new = [port if "/" in port else f"{port}/tcp" for port in wanted]
    if set(before) - set(new):
        raise ValueError("Exposed ports cannot be removed")
    added = [port for port in new if port not in before]
    return [f"EXPOSE {' '.join(added)}"] if added else []


def _volumes(before: tuple[str, ...], wanted: tuple[str, ...]) -> list[str]:
    if set(before) - set(wanted):
        raise ValueError("Declared volumes cannot be removed")
    added = [_single_line(path) for path in wanted if path not in before]
    if any(not path.startswith("/") for path in added):
        raise ValueError("Volume paths must be absolute")
    return [f"VOLUME {json.dumps(added)}"] if added else []


def _health(before: MetadataForm, wanted: MetadataForm) -> list[str]:
    fields = ("healthcheck", "health_interval", "health_timeout", "health_retries")
    if all(getattr(before, name) == getattr(wanted, name) for name in fields):
        return []
    command = _single_line(wanted.healthcheck.strip())
    if not command:
        return ["HEALTHCHECK NONE"]
    options = [
        f"--{name}={value}{unit}"
        for name, value, unit in (
            ("interval", wanted.health_interval, "s"),
            ("timeout", wanted.health_timeout, "s"),
            ("retries", wanted.health_retries, ""),
        )
        if value > 0
    ]
    return [" ".join(["HEALTHCHECK", *options, "CMD", command])]


def _exec_form(command: str) -> str:
    return json.dumps(shlex.split(command))


def normalized(form: MetadataForm) -> MetadataForm:
    """Strip surrounding spaces from the free-text fields."""
    return replace(
        form,
        cmd=form.cmd.strip(),
        entrypoint=form.entrypoint.strip(),
        user=form.user.strip(),
        working_dir=form.working_dir.strip(),
        stop_signal=form.stop_signal.strip(),
        healthcheck=form.healthcheck.strip(),
    )
