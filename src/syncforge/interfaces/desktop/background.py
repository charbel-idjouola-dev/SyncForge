"""Run slow work (reading or copying files) without freezing the window."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QTimer

from syncforge.infrastructure.run_lock import exclusive

type Done = Callable[[object], None]
"""Receives the result, or the exception raised."""
type Runner = Callable[[Callable[[], object], Done], None]

_POLL_MS = 100


class Background:
    """One task at a time, in a worker thread; ``done`` is called in the window's thread."""

    def __init__(self) -> None:
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="syncforge")

    def __call__(self, work: Callable[[], object], done: Done) -> None:
        future = self._executor.submit(work)
        self._wait(future, done)

    def _wait(self, future: Future[object], done: Done) -> None:
        if not future.done():
            QTimer.singleShot(_POLL_MS, lambda: self._wait(future, done))
            return
        error = future.exception()
        done(error if error is not None else future.result())

    def shutdown(self) -> None:
        """Wait for the task in progress: quitting never cuts a copy in silence (D09.7)."""
        self._executor.shutdown(wait=True)


def immediately(work: Callable[[], object], done: Done) -> None:
    """Same contract, in the calling thread (tests)."""
    try:
        result = work()
    except Exception as error:
        done(error)
        return
    done(result)


def locked(run: Runner, folder: Path) -> Runner:
    """Each task holds the lock shared with the automatic pass (D09-f)."""

    def runner(work: Callable[[], object], done: Done) -> None:
        def guarded() -> object:
            with exclusive(folder):
                return work()

        run(guarded, done)

    return runner
