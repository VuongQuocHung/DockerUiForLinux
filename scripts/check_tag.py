"""Refuse to release anything but an annotated ``vX.Y.Z`` tag on ``main``.

usage: python scripts/check_tag.py TAG
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

_TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")


def is_release_name(tag: str) -> bool:
    """Tell whether the name is ``vX.Y.Z`` without leading zeros."""
    return _TAG.fullmatch(tag) is not None


def check_tag(tag: str, repository: Path, main_branch: str = "origin/main") -> str:
    """Return why the tag cannot be released, or "" when it can."""
    if not is_release_name(tag):
        return f"{tag!r} is not of the form vX.Y.Z"

    def git(*arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(repository), *arguments], capture_output=True, text=True, check=False
        )

    reference = f"refs/tags/{tag}"
    if git("cat-file", "-t", reference).stdout.strip() != "tag":
        return f"{tag} is not an annotated tag"
    if git("merge-base", "--is-ancestor", f"{reference}^{{commit}}", main_branch).returncode != 0:
        return f"{tag} does not point to a commit on {main_branch}"
    return ""


def main(arguments: list[str]) -> int:
    """Check the tag named on the command line in the current repository."""
    if len(arguments) != 1:
        print("usage: check_tag.py TAG", file=sys.stderr)
        return 2
    problem = check_tag(arguments[0], Path.cwd())
    if problem:
        print(problem, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
