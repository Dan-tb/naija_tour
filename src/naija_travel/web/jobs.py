"""Runs one trip at a time in the background.

The flow reports progress from its own threads, which must not touch Streamlit. So a job
only records what happened, and the page reads it. The page can be reloaded meanwhile.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from ..flow import TripResult
from ..models import TripRequest

Say = Callable[[str], None]


class Job:
    def __init__(self, trip: TripRequest, work: Callable[[Say], TripResult]):
        self.trip = trip
        self.lines: list[str] = []
        self.result: TripResult | None = None
        self.error: str | None = None
        self._work = work
        self._started = time.monotonic()
        self._ended: float | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        try:
            self.result = self._work(self.lines.append)
        except Exception as exc:  # shown on the page; nobody else is waiting for it
            self.error = f"{type(exc).__name__}: {' '.join(str(exc).split())[:300]}"
        finally:
            self._ended = time.monotonic()

    @property
    def running(self) -> bool:
        return self._ended is None

    @property
    def seconds(self) -> int:
        return int((self._ended or time.monotonic()) - self._started)


class Desk:
    """Holds the current job. Shared by every browser tab."""

    def __init__(self) -> None:
        self.job: Job | None = None
        self._lock = threading.Lock()

    def start(self, trip: TripRequest, work: Callable[[Say], TripResult]) -> bool:
        """False if a trip is already being researched: each one opens several browsers."""
        with self._lock:
            if self.job and self.job.running:
                return False
            self.job = Job(trip, work)
            self.job._thread.start()
            return True
