"""Tests for `docker_ui.__main__`."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

from docker_ui.__main__ import main


class MainTests(unittest.TestCase):
    """Tests for the process entry point."""

    def test_returns_zero(self) -> None:
        """The stub entry point exits successfully."""
        with (
            tempfile.TemporaryDirectory() as state_dir,
            mock.patch.dict(os.environ, {"XDG_STATE_HOME": state_dir}, clear=False),
        ):
            exit_code = main()
        self.assertEqual(exit_code, 0)


if __name__ == "__main__":
    unittest.main()
