"""Choices of the first-run assistant (D09.1): pure rules, no input or output.

Owner's choices (2026-12-10): the assistant opens by itself while nothing is
protected, and from the Accueil page afterwards; it offers the three policies
(backup with versions by default); after the simulation and a confirmation, the
first copy runs in the assistant.

The names and places on the drive are those of the lab, so that both see the same
protections.
"""

import threading
from dataclasses import dataclass
from enum import StrEnum

from syncforge.domain.enums import SetPolicy
from syncforge.domain.paths import RelativePath, make_relative_path

RESERVE_BYTES = 64 * 1024**2
"""Free space always left on the drive (the backup engine's reserve)."""

POLICIES = (SetPolicy.VERSIONED, SetPolicy.MIRROR, SetPolicy.TWO_WAY)
DEFAULT_POLICY = SetPolicy.VERSIONED


class DriveState(StrEnum):
    READY = "ready"
    """Prepared by SyncForge and recognised with certainty."""
    NEW = "new"
    """Never prepared: SyncForge can prepare it (a .syncforge folder, nothing else)."""
    NOT_REMOVABLE = "not_removable"
    READ_ONLY = "read_only"
    UNCERTAIN = "uncertain"
    """Prepared, but SyncForge is not certain which drive it is: never written."""


@dataclass(frozen=True, slots=True)
class DriveOption:
    mount_point: str
    label: str
    state: DriveState
    free_bytes: int | None = None

    @property
    def usable(self) -> bool:
        return self.state in (DriveState.READY, DriveState.NEW)


def protection_name(folder: str, policy: SetPolicy) -> str:
    """``Documents``, ``Documents mirror`` or ``Documents sync``, as in the lab."""
    match policy:
        case SetPolicy.VERSIONED:
            return folder
        case SetPolicy.MIRROR:
            return f"{folder} mirror"
        case SetPolicy.TWO_WAY:
            return f"{folder} sync"


def place_on_drive(folder: str, policy: SetPolicy) -> RelativePath:
    """Where the copies go on the drive, from its root."""
    top = {
        SetPolicy.VERSIONED: "SyncForge Backups",
        SetPolicy.MIRROR: "SyncForge Mirrors",
        SetPolicy.TWO_WAY: "SyncForge Sync",
    }[policy]
    return make_relative_path(f"{top}/{folder}")


@dataclass(frozen=True, slots=True)
class Simulation:
    """What the first copy will do, computed without writing anything."""

    name: str
    policy: SetPolicy
    destination: str
    """Shown to the person: ``D:\\SyncForge Backups\\Documents``."""
    files: int
    bytes_to_copy: int
    unreadable: tuple[str, ...]
    free_bytes: int
    prepare_drive: bool
    from_drive: int = 0
    """Two-way only: files already on the drive that will come to the computer."""

    @property
    def space_needed(self) -> int:
        return self.bytes_to_copy + RESERVE_BYTES

    @property
    def enough_space(self) -> bool:
        return self.space_needed <= self.free_bytes

    @property
    def total_steps(self) -> int:
        return self.files + self.from_drive


class Progress:
    """Files handled so far, written by the worker and read by the window."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seen: set[str] = set()
        self.total = 0

    def saw(self, key: str) -> None:
        with self._lock:
            self._seen.add(key)

    @property
    def done(self) -> int:
        with self._lock:
            return min(len(self._seen), self.total) if self.total else len(self._seen)


class StopRequest:
    """Asked by the window; the engines stop after the file in progress."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def request(self) -> None:
        self._event.set()

    @property
    def is_cancellation_requested(self) -> bool:
        return self._event.is_set()


@dataclass(frozen=True, slots=True)
class Started:
    """The outcome of the first copy."""

    name: str
    policy: SetPolicy
    destination: str
    status: str
    """``completed``, ``partial``, ``cancelled`` or ``failed``."""
    copied: int
    bytes_copied: int
    failed: tuple[str, ...]
    note: str | None
    recovery_problem: str | None
    to_computer: int = 0

    @property
    def done(self) -> bool:
        return self.status == "completed"
