"""Following a folder over time (milestone 09 g): copy now, stop, resume.

The outcome of a copy launched from the application. Deletions found in a mirror or
a two-way synchronisation are never applied here: they wait in the Decisions page
(owner's choice of 2026-12-10), as for the automatic tasks.
"""

from dataclasses import dataclass

from syncforge.application.first_run import RESERVE_BYTES
from syncforge.domain.enums import SetPolicy


@dataclass(frozen=True, slots=True)
class RunOutcome:
    name: str
    policy: SetPolicy
    status: str
    """``completed``, ``partial``, ``cancelled`` or ``failed``."""
    copied: int
    """Files copied to the drive."""
    bytes_copied: int
    failed: tuple[str, ...]
    note: str | None
    recovery_problem: str | None
    to_computer: int = 0
    """Two-way: files copied from the drive to the computer."""
    deletions_waiting: int = 0
    """Deletions found but left to the Decisions page."""
    deleted: tuple[str, ...] = ()
    """Their paths, in the folder."""
    conflicts_waiting: int = 0

    @property
    def done(self) -> bool:
        return self.status == "completed"


@dataclass(frozen=True, slots=True)
class RunPlan:
    """What a copy of a followed folder would do now (UI-15). Computed without writing."""

    name: str
    policy: SetPolicy
    new: tuple[str, ...]
    modified: tuple[str, ...]
    moved: tuple[tuple[str, str], ...]
    deleted: tuple[str, ...]
    """Missing from the computer. Backup: their copies stay; mirror and two-way: they
    wait in the Décisions page (deleted on the drive, for a two-way, in ``deleted_on_drive``)."""
    unchanged: int
    bytes_to_copy: int
    free_bytes: int
    rules: tuple[str, ...] = ()
    to_computer: tuple[str, ...] = ()
    deleted_on_drive: tuple[str, ...] = ()
    conflicts: int = 0
    unreadable: tuple[str, ...] = ()

    @property
    def nothing_to_copy(self) -> bool:
        return not (self.new or self.modified or self.moved or self.to_computer)

    @property
    def enough_space(self) -> bool:
        return self.bytes_to_copy + RESERVE_BYTES <= self.free_bytes
