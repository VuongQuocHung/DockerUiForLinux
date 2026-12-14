"""Process entry point for ``python -m docker_ui`` and the packaged executable."""

from __future__ import annotations

import sys
from collections.abc import Callable

from docker_ui.logging_config import configure_logging, install_excepthook


def main(run_application: Callable[[list[str]], int] | None = None) -> int:
    """Set up logging, then run the GTK application.

    Args:
        run_application: replaces the GTK application, for tests.

    Returns:
        The process exit code.
    """
    install_excepthook(configure_logging())
    if run_application is None:
        # Imported late: GTK is not needed to import or test the rest.
        from docker_ui.app import run  # pylint: disable=import-outside-toplevel

        run_application = run
    return run_application(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
