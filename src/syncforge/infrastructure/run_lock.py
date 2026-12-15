"""One writer at a time: the application or the automatic pass (D09-f).

The automatic pass (``run-due``, started by the Task Scheduler) and the application
take the same lock file next to the catalog. Whoever comes second does not wait in
silence: the automatic pass skips its turn (the next pass comes within 6 hours), the
application says that an automatic pass is running. A lock older than 12 hours is
left by a crash and is taken over.
"""

import contextlib
import os
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path

from syncforge.application.errors import SyncForgeError

RUN_LOCK = "run-due.lock"
STALE_LOCK = timedelta(hours=12)


class Busy(SyncForgeError):
    pass


def take_run_lock(folder: Path, now: datetime, *, holder: str = "run-due") -> Path | None:
    """The lock, or ``None`` when someone else holds it."""
    folder.mkdir(parents=True, exist_ok=True)
    lock = folder / RUN_LOCK
    with contextlib.suppress(FileNotFoundError):
        age = now - datetime.fromtimestamp(lock.stat().st_mtime, UTC)
        if age > STALE_LOCK:
            lock.unlink()
    try:
        with lock.open("x", encoding="utf-8") as stream:
            stream.write(f"{os.getpid()} {holder}\n")
    except FileExistsError:
        return None
    return lock


def holder(folder: Path) -> str | None:
    """``run-due`` or ``app`` while the lock is held."""
    try:
        text = (folder / RUN_LOCK).read_text(encoding="utf-8").split()
    except OSError:
        return None
    return text[1] if len(text) > 1 else "run-due"


@contextlib.contextmanager
def exclusive(folder: Path, *, holder_name: str = "app") -> Generator[None]:
    lock = take_run_lock(folder, datetime.now(UTC), holder=holder_name)
    if lock is None:
        if holder(folder) == "app":
            raise Busy("SyncForge est déjà en train de travailler : réessayez dans un instant.")
        raise Busy(
            "Un passage automatique de SyncForge est en cours : réessayez dans quelques minutes."
        )
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)
