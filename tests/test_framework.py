"""Tests for tasks, polling, notifications and formatting."""

from __future__ import annotations

import threading
import unittest
from collections.abc import Callable

from docker_ui.notifications import Notifier
from docker_ui.polling import PollJob
from docker_ui.tasks import TaskRunner
from docker_ui.ui import formatting


class _Loop:
    """Collects callbacks posted to the "main thread"."""

    def __init__(self) -> None:
        self.queue: list[Callable[[], None]] = []
        self.posted = threading.Semaphore(0)

    def deliver(self, callback: Callable[[], None]) -> None:
        """Queue a callback."""
        self.queue.append(callback)
        self.posted.release()

    def run_one(self) -> None:
        """Wait for and run one callback."""
        assert self.posted.acquire(timeout=5)  # pylint: disable=consider-using-with
        self.queue.pop(0)()


class TaskRunnerTests(unittest.TestCase):
    """Tests for `TaskRunner`."""

    def setUp(self) -> None:
        """Create a runner with a manual main loop."""
        self.loop = _Loop()
        self.runner = TaskRunner(self.loop.deliver)
        self.addCleanup(self.runner.shutdown)

    def test_result_is_delivered_on_the_loop(self) -> None:
        """Success reaches the callback only when the loop runs it."""
        results: list[int] = []
        self.runner.run(lambda: 3, results.append, self.fail)
        self.loop.run_one()
        self.assertEqual(results, [3])

    def test_labelled_failure_is_logged(self) -> None:
        """A background operation logs its start and failure."""
        errors: list[Exception] = []

        def work() -> None:
            raise OSError("disk")

        with self.assertLogs("docker_ui.tasks", "INFO") as logs:
            self.runner.run(work, lambda _: None, errors.append, label="pull x")
            self.loop.run_one()
        self.assertIsInstance(errors[0], OSError)
        self.assertIn("failed: pull x", logs.output[-1])


class PollJobTests(unittest.TestCase):
    """Tests for `PollJob`."""

    def setUp(self) -> None:
        """Create a job over a controllable fetch."""
        self.loop = _Loop()
        runner = TaskRunner(self.loop.deliver)
        self.addCleanup(runner.shutdown)
        self.calls = 0
        self.broken = False
        self.active = True
        self.applied: list[int] = []
        self.errors: list[Exception] = []

        def fetch() -> int:
            self.calls += 1
            if self.broken:
                raise OSError("down")
            return self.calls

        self.job: PollJob[int] = PollJob(
            runner, fetch, self.applied.append, self.errors.append, lambda: self.active
        )

    def test_one_request_at_a_time(self) -> None:
        """A tick while the previous one is pending does nothing."""
        self.job.tick()
        self.job.tick()
        self.loop.run_one()
        self.assertEqual((self.calls, self.applied), (1, [1]))

    def test_inactive_view_is_not_polled(self) -> None:
        """Hidden views make no requests."""
        self.active = False
        self.assertTrue(self.job.tick())
        self.assertEqual(self.calls, 0)

    def test_stale_result_is_dropped(self) -> None:
        """After a reset the old answer is ignored."""
        self.job.tick()
        self.job.reset()
        self.loop.run_one()
        self.assertEqual(self.applied, [])

    def test_errors_are_logged_once_per_run(self) -> None:
        """Consecutive failures log once but are all reported to the view."""
        self.broken = True
        with self.assertLogs("docker_ui.polling", "WARNING") as logs:
            for _ in range(3):
                self.job.tick()
                self.loop.run_one()
        self.assertEqual((len(logs.output), len(self.errors)), (1, 3))


class NotifierTests(unittest.TestCase):
    """Tests for `Notifier`."""

    def _notify(self, focused: bool, enabled: bool) -> tuple[list[str], list[str]]:
        toasts: list[str] = []
        system: list[str] = []
        notifier = Notifier(
            lambda: focused, toasts.append, lambda: enabled, lambda title, _: system.append(title)
        )
        notifier.notify("Done", "image")
        return toasts, system

    def test_exactly_one_channel(self) -> None:
        """Focus picks the toast; the setting silences only notifications."""
        self.assertEqual(self._notify(True, False), (["Done: image"], []))
        self.assertEqual(self._notify(False, True), ([], ["Done"]))
        self.assertEqual(self._notify(False, False), ([], []))

    def test_undo_goes_to_the_toast(self) -> None:
        """A reversible action hands its undo to the toast."""
        offered: list[object] = []
        notifier = Notifier(
            lambda: True, lambda _, undo: offered.append(undo), lambda: True, lambda *_: None
        )

        def undo() -> None:
            offered.clear()

        notifier.notify("Removed app:1", undo=undo)
        self.assertEqual(offered, [undo])


class FormattingTests(unittest.TestCase):
    """Tests for `ui.formatting`."""

    def test_sizes(self) -> None:
        """Decimal units with one digit."""
        self.assertEqual(formatting.human_size(999), "999 B")
        self.assertEqual(formatting.human_size(2_344_000_000), "2.3 GB")

    def test_chart_geometry(self) -> None:
        """Shares sum to one and axes end on round numbers."""
        self.assertEqual(formatting.shares([1, 3]), [0.25, 0.75])
        self.assertEqual(formatting.shares([0, 0]), [0.0, 0.0])
        self.assertEqual(formatting.axis_maximum([3, 4200]), 5000.0)
        self.assertEqual(formatting.axis_maximum([]), 1.0)

    def test_short_id(self) -> None:
        """The digest prefix is removed."""
        self.assertEqual(formatting.short_id("sha256:" + "a" * 64), "a" * 12)


if __name__ == "__main__":
    unittest.main()
