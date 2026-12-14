"""Configure the application's rotating log file.

The log file's location follows the XDG Base Directory Specification
(https://specifications.freedesktop.org/basedir/latest/). Rotation is
handled by ``logging.handlers.RotatingFileHandler``
(https://docs.python.org/3/library/logging.handlers.html).

Only this module decides *where* and *how* log records are written. What
gets logged, and at what level, is each caller's decision; this module
never logs business events itself.
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import sys
from datetime import datetime
from pathlib import Path
from types import TracebackType

LOGGER_NAME = "docker_ui"
LOG_FILE_NAME = "docker-ui.log"
MAX_BYTES = 5 * 1024 * 1024
BACKUP_COUNT = 3
_DIR_MODE = 0o700
_FILE_MODE = 0o600
_LOG_FORMAT = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"


class _LocalTimeFormatter(logging.Formatter):
    """Formats records with a timezone-aware ISO 8601 timestamp."""

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:  # noqa: N802
        """Return the record's creation time as a local, offset-aware timestamp.

        Overrides ``logging.Formatter.formatTime``; see
        https://docs.python.org/3/library/logging.html#logging.Formatter.formatTime.
        """
        del datefmt  # unused: this formatter always uses ISO 8601 with offset
        moment = datetime.fromtimestamp(record.created).astimezone()
        return moment.isoformat(timespec="seconds")


def get_state_dir() -> Path:
    """Return the directory that holds the application's log files.

    Uses ``$XDG_STATE_HOME/docker-ui`` when ``XDG_STATE_HOME`` is set to an
    absolute path, and ``~/.local/state/docker-ui`` otherwise (unset, empty,
    or a relative value all fall back), per
    https://specifications.freedesktop.org/basedir/latest/.
    """
    xdg_state_home = os.environ.get("XDG_STATE_HOME", "")
    base = Path(xdg_state_home) if xdg_state_home else None
    if base is None or not base.is_absolute():
        base = Path.home() / ".local" / "state"
    return base / "docker-ui"


def get_log_path() -> Path:
    """Return the path of the log file currently being written."""
    return get_state_dir() / LOG_FILE_NAME


def configure_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure and return the ``docker_ui`` logger.

    Idempotent: a second call replaces the handler installed by the first
    instead of stacking handlers. If the log file cannot be created (for
    example, a read-only home directory), the application keeps running
    without file logging; the failure is reported once, through the
    returned logger itself.

    Args:
        level: the minimum level written to the log file. Requirements fix
            this at ``logging.INFO``; tests may pass a different level.

    Returns:
        The configured ``docker_ui`` logger. Modules log through a child of
        it, by calling ``logging.getLogger(__name__)``.
    """
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False
    for old_handler in list(logger.handlers):
        logger.removeHandler(old_handler)
        old_handler.close()

    try:
        handler: logging.Handler = _build_file_handler()
    except OSError:
        logger.addHandler(logging.NullHandler())
        logger.error("Could not open the log file at %s", get_log_path(), exc_info=True)
        return logger

    handler.setFormatter(_LocalTimeFormatter(_LOG_FORMAT))
    logger.addHandler(handler)
    return logger


def _build_file_handler() -> logging.handlers.RotatingFileHandler:
    """Create the rotating file handler, creating its directory if needed."""
    state_dir = get_state_dir()
    state_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(state_dir, _DIR_MODE)
    log_path = get_log_path()
    handler = logging.handlers.RotatingFileHandler(
        log_path, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8"
    )
    os.chmod(log_path, _FILE_MODE)
    return handler


def install_excepthook(logger: logging.Logger) -> None:
    """Route uncaught exceptions to ``logger`` instead of only stderr.

    ``KeyboardInterrupt`` is left to the default hook so Ctrl-C still exits
    cleanly without being logged as an error.
    """

    def _handle(
        exc_type: type[BaseException],
        exc_value: BaseException,
        exc_tb: TracebackType | None,
    ) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        logger.critical("Uncaught exception", exc_info=(exc_type, exc_value, exc_tb))

    sys.excepthook = _handle
