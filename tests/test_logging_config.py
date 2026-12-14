"""Tests for `docker_ui.logging_config`."""

from __future__ import annotations

import logging
import logging.handlers as logging_handlers
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from docker_ui import logging_config


class GetStateDirTests(unittest.TestCase):
    """Tests for `get_state_dir`'s XDG fallback rules."""

    def test_uses_xdg_state_home_when_absolute(self) -> None:
        """An absolute `XDG_STATE_HOME` is used as-is."""
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": "/tmp/xdg-state"}, clear=False):
            self.assertEqual(logging_config.get_state_dir(), Path("/tmp/xdg-state/docker-ui"))

    def test_falls_back_when_xdg_state_home_unset(self) -> None:
        """An unset `XDG_STATE_HOME` falls back to `~/.local/state`."""
        with (
            tempfile.TemporaryDirectory() as home,
            mock.patch.dict(os.environ, {}, clear=False),
            mock.patch.object(Path, "home", return_value=Path(home)),
        ):
            os.environ.pop("XDG_STATE_HOME", None)
            expected = Path(home) / ".local" / "state" / "docker-ui"
            self.assertEqual(logging_config.get_state_dir(), expected)

    def test_falls_back_when_xdg_state_home_empty(self) -> None:
        """An empty `XDG_STATE_HOME` falls back to `~/.local/state`."""
        with (
            tempfile.TemporaryDirectory() as home,
            mock.patch.dict(os.environ, {"XDG_STATE_HOME": ""}, clear=False),
            mock.patch.object(Path, "home", return_value=Path(home)),
        ):
            expected = Path(home) / ".local" / "state" / "docker-ui"
            self.assertEqual(logging_config.get_state_dir(), expected)

    def test_falls_back_when_xdg_state_home_relative(self) -> None:
        """A relative `XDG_STATE_HOME` falls back to `~/.local/state`."""
        with (
            tempfile.TemporaryDirectory() as home,
            mock.patch.dict(os.environ, {"XDG_STATE_HOME": "relative/path"}, clear=False),
            mock.patch.object(Path, "home", return_value=Path(home)),
        ):
            expected = Path(home) / ".local" / "state" / "docker-ui"
            self.assertEqual(logging_config.get_state_dir(), expected)


class ConfigureLoggingTests(unittest.TestCase):
    """Tests for `configure_logging`."""

    def setUp(self) -> None:
        """Point XDG_STATE_HOME at a throwaway directory for each test."""
        self._tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"XDG_STATE_HOME": self._tmp.name}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._reset_logger)

    @staticmethod
    def _reset_logger() -> None:
        logger = logging.getLogger(logging_config.LOGGER_NAME)
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()

    def test_creates_log_file_with_restrictive_permissions(self) -> None:
        """The log directory and file are only readable by their owner."""
        logging_config.configure_logging()
        log_path = logging_config.get_log_path()
        self.assertTrue(log_path.exists())
        dir_mode = stat.S_IMODE(log_path.parent.stat().st_mode)
        file_mode = stat.S_IMODE(log_path.stat().st_mode)
        self.assertEqual(dir_mode, 0o700)
        self.assertEqual(file_mode, 0o600)

    def test_writes_info_and_above_only(self) -> None:
        """DEBUG records are dropped; INFO and above are written."""
        logger = logging_config.configure_logging()
        logger.debug("should not appear")
        logger.info("should appear")
        for handler in logger.handlers:
            handler.flush()
        content = logging_config.get_log_path().read_text(encoding="utf-8")
        self.assertNotIn("should not appear", content)
        self.assertIn("should appear", content)

    def test_second_call_replaces_handler_instead_of_stacking(self) -> None:
        """Calling `configure_logging` twice leaves exactly one handler."""
        logging_config.configure_logging()
        logging_config.configure_logging()
        logger = logging.getLogger(logging_config.LOGGER_NAME)
        self.assertEqual(len(logger.handlers), 1)

    def test_rotation_parameters_match_requirements(self) -> None:
        """Rotation is at 5 MiB, keeping 3 backups, per REQUIREMENTS.md."""
        logger = logging_config.configure_logging()
        handler = logger.handlers[0]
        assert isinstance(handler, logging_handlers.RotatingFileHandler)
        self.assertEqual(handler.maxBytes, 5 * 1024 * 1024)
        self.assertEqual(handler.backupCount, 3)

    def test_falls_back_to_null_handler_when_directory_is_unwritable(self) -> None:
        """A failure to create the log directory does not raise."""
        with mock.patch.object(Path, "mkdir", side_effect=OSError("no permission")):
            logger = logging_config.configure_logging()
        self.assertEqual(len(logger.handlers), 1)
        self.assertIsInstance(logger.handlers[0], logging.NullHandler)


class InstallExcepthookTests(unittest.TestCase):
    """Tests for `install_excepthook`."""

    def setUp(self) -> None:
        """Remember the current hook so it can be restored afterwards."""
        self._original_hook = sys.excepthook
        self.addCleanup(self._restore_hook)

    def _restore_hook(self) -> None:
        sys.excepthook = self._original_hook

    def test_logs_uncaught_exceptions(self) -> None:
        """A non-`KeyboardInterrupt` exception is logged as critical."""
        logger = mock.create_autospec(logging.Logger, instance=True)
        logging_config.install_excepthook(logger)
        with self.assertRaises(ValueError) as catcher:
            raise ValueError("boom")
        exc = catcher.exception
        sys.excepthook(type(exc), exc, exc.__traceback__)
        logger.critical.assert_called_once()

    def test_keyboard_interrupt_is_not_logged(self) -> None:
        """`KeyboardInterrupt` is left to the default hook, not logged."""
        logger = mock.create_autospec(logging.Logger, instance=True)
        logging_config.install_excepthook(logger)
        with mock.patch("sys.__excepthook__") as original_hook:
            with self.assertRaises(KeyboardInterrupt) as catcher:
                raise KeyboardInterrupt
            exc = catcher.exception
            sys.excepthook(type(exc), exc, exc.__traceback__)
        logger.critical.assert_not_called()
        original_hook.assert_called_once()


if __name__ == "__main__":
    unittest.main()
