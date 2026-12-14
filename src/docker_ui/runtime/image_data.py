"""Parsing of ``image inspect`` answers, which Docker and libpod share."""

from __future__ import annotations

from collections.abc import Mapping

from docker_ui.runtime import payload
from docker_ui.runtime.base import (
    ContainerRuntimeError,
    Healthcheck,
    HistoryEntry,
    ImageConfig,
    ImageDetail,
)

_NANOSECONDS = 1_000_000_000


def _strings(data: object, *keys: str) -> tuple[str, ...]:
    return tuple(item for item in payload.sequence(data, *keys) if isinstance(item, str))


def healthcheck(data: Mapping[str, object]) -> Healthcheck | None:
    """Read a ``Healthcheck`` object, or None when the image declares none."""
    test = _strings(data, "Test")
    if not test or test[0] == "NONE":
        return None
    return Healthcheck(
        test,
        interval=payload.integer(data, "Interval") // _NANOSECONDS,
        timeout=payload.integer(data, "Timeout") // _NANOSECONDS,
        retries=payload.integer(data, "Retries"),
    )


def image_detail(data: Mapping[str, object], history: tuple[HistoryEntry, ...]) -> ImageDetail:
    """Build an `ImageDetail` from the two answers."""
    config = payload.mapping(data, "Config")
    probe = payload.mapping(config, "Healthcheck") or payload.mapping(data, "Healthcheck")
    return ImageDetail(
        id=payload.text(data, "Id"),
        tags=tuple(tag for tag in _strings(data, "RepoTags") if tag != "<none>:<none>"),
        digests=_strings(data, "RepoDigests"),
        architecture=payload.text(data, "Architecture"),
        os=payload.text(data, "Os"),
        variant=payload.text(data, "Variant"),
        created=payload.timestamp(data.get("Created")),
        size=payload.integer(data, "Size"),
        layers=_strings(data, "RootFS", "Layers"),
        history=history,
        config=ImageConfig(
            labels=tuple(
                sorted(
                    (str(key), str(value))
                    for key, value in payload.mapping(config, "Labels").items()
                )
            ),
            env=_strings(config, "Env"),
            cmd=_strings(config, "Cmd"),
            entrypoint=_strings(config, "Entrypoint"),
            user=payload.text(config, "User"),
            working_dir=payload.text(config, "WorkingDir"),
            exposed_ports=tuple(sorted(str(p) for p in payload.mapping(config, "ExposedPorts"))),
            volumes=tuple(sorted(str(v) for v in payload.mapping(config, "Volumes"))),
            stop_signal=payload.text(config, "StopSignal"),
            healthcheck=healthcheck(probe),
        ),
    )


def history_entries(items: object) -> tuple[HistoryEntry, ...]:
    """Read a ``history`` answer, newest step first."""
    if not isinstance(items, list):
        return ()
    return tuple(
        HistoryEntry(
            created=payload.timestamp(payload.optional_integer(item, "Created")),
            command=payload.text(item, "CreatedBy"),
            size=payload.integer(item, "Size"),
        )
        for item in items
    )


def check_stream(line: object) -> None:
    """Raise if one line of a pull, build or load stream reports a failure.

    These endpoints answer 200 and put errors inside the stream.

    Raises:
        ContainerRuntimeError: the line carries an error.
    """
    message = payload.text(line, "error") or payload.text(line, "errorDetail", "message")
    if message:
        raise ContainerRuntimeError(message)
