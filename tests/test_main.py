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
        """The application's exit status is returned."""
        with (
            tempfile.TemporaryDirectory() as state_dir,
            mock.patch.dict(os.environ, {"XDG_STATE_HOME": state_dir}, clear=False),
        ):
            exit_code = main(lambda arguments: 7)
        self.assertEqual(exit_code, 7)


if __name__ == "__main__":
    unittest.main()
