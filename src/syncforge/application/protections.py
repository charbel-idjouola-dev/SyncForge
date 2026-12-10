"""Following a folder over time (milestone 09 g): copy now, stop, resume.

The outcome of a copy launched from the application. Deletions found in a mirror or
a two-way synchronisation are never applied here: they wait in the Decisions page
(owner's choice of 2026-12-10), as for the automatic tasks.
"""

from dataclasses import dataclass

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
