"""``docker-ui --self-test``: load everything the application needs, without a window.

The release build runs it to find a library missing from the packaged file.
"""

from __future__ import annotations

import importlib

_TYPELIBS = (("Gtk", "4.0"), ("Adw", "1"), ("Vte", "3.91"), ("Secret", "1"))


def run_self_test() -> int:
    """Import the application and its typelibs.

    Returns:
        0; a missing part raises instead.
    """
    gi = importlib.import_module("gi")
    for namespace, version in _TYPELIBS:
        gi.require_version(namespace, version)
        importlib.import_module(f"gi.repository.{namespace}")
    importlib.import_module("docker_ui.app")
    importlib.import_module("docker_ui.shell")
    print("self-test passed")
    return 0
