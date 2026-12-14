"""Run blocking calls on worker threads and hand results to the main thread."""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial

_LOGGER = logging.getLogger(__name__)

# Schedules a callback on the main loop (``GLib.idle_add`` in the application).
Deliver = Callable[[Callable[[], None]], None]


class TaskRunner:
    """A thread pool whose callbacks always run on the main thread.

    Only the main thread may touch GTK widgets, see
    https://docs.gtk.org/gtk4/section-threading.html.
    """

    def __init__(self, deliver: Deliver, max_workers: int = 8) -> None:
        """Create the pool; `deliver` schedules callbacks on the main loop."""
        self._deliver = deliver
        self._executor = ThreadPoolExecutor(max_workers, thread_name_prefix="docker-ui")
        self._closed = False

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
                    _LOGGER.error("Background task failed: %s: %s", label, error)
                self._post(partial(on_error, error))
            else:
                if label:
                    _LOGGER.info("Background task finished: %s", label)
                self._post(partial(on_success, result))

        self._executor.submit(task)

    def shutdown(self) -> None:
        """Drop queued work and stop delivering results. Does not block."""
        self._closed = True
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _post(self, callback: Callable[[], None]) -> None:
        def guarded() -> None:
            if not self._closed:
                callback()

        if not self._closed:
            self._deliver(guarded)
