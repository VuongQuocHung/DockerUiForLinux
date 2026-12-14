"""One polled view: at most one request in flight, stale answers dropped.

The application drives `PollJob.tick` with ``GLib.timeout_add_seconds``
(https://docs.gtk.org/glib/func.timeout_add_seconds.html); this module holds
only the rules, so it needs no main loop.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from docker_ui.tasks import TaskRunner

_LOGGER = logging.getLogger(__name__)

LIST_INTERVAL_SECONDS = 2
STATS_INTERVAL_SECONDS = 1


class PollJob[T]:  # pylint: disable=too-many-instance-attributes
    """Fetch a view's state repeatedly.

    A failed poll leaves the view's last state alone, reports the error, and
    logs only the first failure of a consecutive run.
    """

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        runner: TaskRunner,
        fetch: Callable[[], T],
        apply: Callable[[T], None],
        fail: Callable[[Exception], None],
        is_active: Callable[[], bool] = lambda: True,
        name: str = "view",
    ) -> None:
        """Set up the job; nothing runs until `tick`."""
        self._runner = runner
        self._fetch = fetch
        self._apply = apply
        self._fail = fail
        self._is_active = is_active
        self._name = name
        self._generation = 0
        self._in_flight = False
        self._failing = False

    def tick(self) -> bool:
        """Poll once if the view is active and idle.

        Returns:
            True, so that a GLib timeout keeps calling.
        """
        if self._in_flight or not self._is_active():
            return True
        self._in_flight = True
        generation = self._generation

        def done(result: T) -> None:
            if generation != self._generation:
                return
            self._in_flight = False
            self._failing = False
            self._apply(result)

        def failed(error: Exception) -> None:
            if generation != self._generation:
                return
            self._in_flight = False
            if not self._failing:
                _LOGGER.warning("Polling %s failed: %s", self._name, error)
                self._failing = True
            self._fail(error)

        self._runner.run(self._fetch, done, failed)
        return True

    def reset(self) -> None:
        """Forget the request in flight, for example after a connection switch."""
        self._generation += 1
        self._in_flight = False
        self._failing = False
