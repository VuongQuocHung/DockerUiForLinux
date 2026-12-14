"""What differs when the application runs as the packaged single file.

See https://pyinstaller.org/en/stable/runtime-information.html.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping


def system_environment(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return the environment for starting a program of the system.

    The packaged file points ``LD_LIBRARY_PATH`` at its own libraries; a system
    program such as ``ssh`` must not load those.
    """
    environment = dict(os.environ if environ is None else environ)
    if not getattr(sys, "frozen", False):
        return environment
    original = environment.pop("LD_LIBRARY_PATH_ORIG", None)
    environment.pop("LD_LIBRARY_PATH", None)
    if original is not None:
        environment["LD_LIBRARY_PATH"] = original
    return environment
