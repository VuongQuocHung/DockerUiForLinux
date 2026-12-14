"""Process entry point for ``python -m docker_ui`` and the packaged executable."""

from __future__ import annotations

import sys

from docker_ui import __version__
from docker_ui.logging_config import configure_logging, install_excepthook


def main() -> int:
    """Configure logging, then hand off to the GTK application.

    The GTK application shell (``docker_ui.app``) is built in a later
    development stage (see ``docs/ROADMAP.md``); until then this entry
    point only wires up logging, so the rest of the foundation can be
    exercised end to end.

    Returns:
        The process exit code.
    """
    logger = configure_logging()
    install_excepthook(logger)
    logger.info("Starting docker-ui %s", __version__)
    print(
        f"docker-ui {__version__}: the GTK application shell is not implemented yet "
        "(see docs/ROADMAP.md, stage 4)."
    )
    logger.info("Exiting docker-ui %s", __version__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
