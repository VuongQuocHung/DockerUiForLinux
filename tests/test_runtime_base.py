"""Tests for `docker_ui.runtime.base` and the JSON helpers."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime
from pathlib import Path

from fake_runtime import FakeRuntime

from docker_ui.runtime import payload
from docker_ui.runtime.base import (
    ContainerRuntimeError,
    Endpoint,
    InUseError,
    NotFoundError,
    PermissionRequiredError,
    RuntimeKind,
    RuntimeUnavailableError,
    TlsConfig,
    compose_project,
    error_from,
)


class EndpointTests(unittest.TestCase):
    """Validation rules of `Endpoint` and `TlsConfig`."""

    def test_valid_endpoints(self) -> None:
        """Each supported scheme is accepted."""
        for url in ("unix:///run/docker.sock", "tcp://host:2376", "ssh://me@host"):
            self.assertIsInstance(Endpoint(RuntimeKind.DOCKER, url), Endpoint)

    def test_invalid_endpoints(self) -> None:
        """Wrong schemes, misplaced options and passwords are rejected."""
        cases: list[tuple[str, TlsConfig | None, Path | None]] = [
            ("http://host", None, None),
            ("unix:///run/docker.sock", TlsConfig(), None),
            ("tcp://host:1", None, Path("/key")),
            ("ssh://me:secret@host", None, None),
        ]
        for url, tls, identity in cases:
            with self.subTest(url=url), self.assertRaises(ValueError):
                Endpoint(RuntimeKind.DOCKER, url, tls, identity)

    def test_client_certificate_needs_its_key(self) -> None:
        """A certificate alone is rejected."""
        with self.assertRaises(ValueError):
            TlsConfig(client_cert=Path("/cert"))


class ErrorFromTests(unittest.TestCase):
    """Tests for `error_from`."""

    def test_status_codes(self) -> None:
        """HTTP statuses select the matching error class."""
        cause = Exception("boom")
        self.assertIsInstance(error_from(cause, 404), NotFoundError)
        self.assertIsInstance(error_from(cause, 409), InUseError)
        self.assertIsInstance(error_from(cause, 403), PermissionRequiredError)
        self.assertIs(type(error_from(cause, 500)), ContainerRuntimeError)

    def test_no_answer_means_unavailable(self) -> None:
        """Without a status the daemon was not reached."""
        self.assertIsInstance(error_from(ConnectionError("refused")), RuntimeUnavailableError)

    def test_wrapped_permission_error_is_found(self) -> None:
        """EACCES buried in exception arguments is still recognized."""
        wrapped = ConnectionError(Exception("aborted", PermissionError(13, "denied")))
        outer = RuntimeError("Error while fetching server API version")
        outer.__cause__ = wrapped
        self.assertIsInstance(error_from(outer), PermissionRequiredError)


class HelperTests(unittest.TestCase):
    """Tests for `compose_project` and `payload`."""

    def test_compose_project(self) -> None:
        """Both compose label spellings are understood."""
        self.assertEqual(compose_project({"com.docker.compose.project": "a"}), "a")
        self.assertEqual(compose_project({"io.podman.compose.project": "b"}), "b")
        self.assertIsNone(compose_project({}))

    def test_payload_defaults_on_missing_or_mistyped_values(self) -> None:
        """Bad values yield empty results instead of raising."""
        data = {"a": {"b": "text"}, "n": None, "flag": True}
        self.assertEqual(payload.text(data, "a", "b"), "text")
        self.assertEqual(payload.integer(data, "a", "b"), 0)
        self.assertEqual(payload.integer(data, "flag"), 0)
        self.assertIsNone(payload.optional_integer(data, "n"))
        self.assertEqual(payload.sequence(data, "a"), ())
        self.assertEqual(payload.mapping(data, "n", "x"), {})

    def test_timestamp_formats(self) -> None:
        """Unix seconds and RFC 3339 with nanoseconds are both accepted."""
        self.assertEqual(payload.timestamp(0), datetime(1970, 1, 1, tzinfo=UTC))
        parsed = payload.timestamp("2026-01-02T03:04:05.123456789Z")
        self.assertEqual(parsed, datetime(2026, 1, 2, 3, 4, 5, 123456, tzinfo=UTC))
        self.assertIsNone(payload.timestamp("soon"))


class FakeRuntimeTests(unittest.TestCase):
    """The fake must satisfy the interface used by services."""

    def test_reports_configured_error(self) -> None:
        """A configured error is raised by calls."""
        runtime = FakeRuntime(error=RuntimeUnavailableError("down"))
        with self.assertRaises(RuntimeUnavailableError):
            runtime.list_containers()


if __name__ == "__main__":
    unittest.main()
