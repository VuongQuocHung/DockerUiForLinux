"""Run blocking calls on worker threads and hand results to the main thread."""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable
from functools import partial

_LOGGER = logging.getLogger(__name__)

# Schedules a callback on the main loop (``GLib.idle_add`` in the application).
Deliver = Callable[[Callable[[], None]], None]


class TaskRunner:
    """A thread pool whose callbacks always run on the main thread.

    Only the main thread may touch GTK widgets, see
    https://docs.gtk.org/gtk4/section-threading.html. The workers are daemon
    threads, so that quitting does not wait for a long pull or copy.
    """

    def __init__(self, deliver: Deliver, max_workers: int = 8) -> None:
        """Create the pool; `deliver` schedules callbacks on the main loop."""
        self._deliver = deliver
        self._closed = False
        self._queue: queue.SimpleQueue[Callable[[], None] | None] = queue.SimpleQueue()
        self._workers = max_workers
        for number in range(max_workers):
            threading.Thread(target=self._work, name=f"docker-ui-{number}", daemon=True).start()

    def run[T](
        self,
        work: Callable[[], T],
        on_success: Callable[[T], None],
        on_error: Callable[[Exception], None],
        label: str | None = None,
    ) -> None:
        """Run `work` in the pool, then one of the callbacks on the main thread.

        Args:
            work: the blocking call.
            on_success: receives the result.
            on_error: receives the exception.
            label: names a background operation; its start and end are logged.
        """
        if self._closed:
            return

        def task() -> None:
            if label:
                _LOGGER.info("Background task started: %s", label)
            try:
                result = work()
            except Exception as error:  # pylint: disable=broad-exception-caught
                if label:
                    # Only the type: the text of a build error can quote
                    # environment values, which must not reach the log file.
                    _LOGGER.error("Background task failed: %s: %s", label, type(error).__name__)
                self._post(partial(on_error, error))
            else:
                if label:
                    _LOGGER.info("Background task finished: %s", label)
                self._post(partial(on_success, result))

        self._queue.put(task)

    def shutdown(self) -> None:
        """Drop queued work and stop delivering results. Does not block."""
        self._closed = True
        for _ in range(self._workers):
            self._queue.put(None)

    def _work(self) -> None:
        while (task := self._queue.get()) is not None:
            if not self._closed:
                task()

    def _post(self, callback: Callable[[], None]) -> None:
        def guarded() -> None:
            if not self._closed:
                callback()

        if not self._closed:
            self._deliver(guarded)
