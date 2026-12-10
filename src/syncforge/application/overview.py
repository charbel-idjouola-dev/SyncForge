"""What the home screen shows: one read-only summary of the catalog (D09.2).

The interface only displays this summary. Every judgement (is a folder protected,
what needs the owner's attention, when is the next automatic pass) is made here,
so that the desktop application holds no business rule (D09).
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from syncforge.domain.enums import SetPolicy, SpaceLevel
from syncforge.domain.retention import space_level

FAILED_RESULTS = frozenset({"failed", "partial", "cancelled", "problems"})
"""Last results of a run that did not fully succeed (operations and automatic tasks)."""


class Protection(StrEnum):
    """The headline of the home screen."""

    NOTHING = "nothing"
    """No folder is followed yet."""
    PROTECTED = "protected"
    """Every folder has been copied at least once and nothing waits for the owner."""
    ATTENTION = "attention"
    """Something waits for the owner: a decision, a failure, a damaged copy, space."""


class AttentionKind(StrEnum):
    CONFLICT = "conflict"
    NEVER_DONE = "never_done"
    LAST_RUN_FAILED = "last_run_failed"
    DAMAGED_COPIES = "damaged_copies"
    SPACE = "space"


@dataclass(frozen=True, slots=True)
class FolderFacts:
    """A followed folder as the catalog knows it: a backup, a mirror or a two-way pair."""

    name: str
    policy: SetPolicy
    source: str
    """The folder of the computer."""
    drive_label: str
    last_done_at: datetime | None
    """Last backup or mirror run that finished, or last file synchronised."""
    last_result: str | None
    """Result of the last run (``completed``, ``partial``, ``failed``...), if known."""
    open_conflicts: int = 0
    automatic_every: timedelta | None = None
    drive_connected: bool = False
    """Its drive is connected and recognised with certainty: it can be copied now."""
    stopped_at: datetime | None = None
    """When the person stopped following it (09 g); ``None`` while followed."""

    @property
    def stopped(self) -> bool:
        return self.stopped_at is not None

    @property
    def last_run_failed(self) -> bool:
        return self.last_done_at is not None and self.last_result in FAILED_RESULTS


@dataclass(frozen=True, slots=True)
class DriveFacts:
    """A drive of the catalog, and what is known of it right now."""

    label: str
    mount_point: str | None
    """Where it is connected now, ``None`` when it is not connected."""
    recognised: bool
    """Connected and recognised with certainty (writes allowed)."""
    capacity_bytes: int | None
    free_bytes: int | None
    last_verified_at: datetime | None
    damaged_copies: int
    """Copies last found damaged or missing."""
    file_system: str | None = None


@dataclass(frozen=True, slots=True)
class AttentionItem:
    kind: AttentionKind
    subject: str
    """The folder or drive concerned."""
    count: int = 1


@dataclass(frozen=True, slots=True)
class DriveStatus:
    facts: DriveFacts
    space: SpaceLevel | None
    """``None`` when the drive is not connected (space unknown)."""

    @property
    def used_ratio(self) -> float | None:
        facts = self.facts
        if facts.capacity_bytes is None or facts.free_bytes is None or facts.capacity_bytes <= 0:
            return None
        return (facts.capacity_bytes - facts.free_bytes) / facts.capacity_bytes


@dataclass(frozen=True, slots=True)
class Overview:
    protection: Protection
    folders: tuple[FolderFacts, ...]
    drives: tuple[DriveStatus, ...]
    attention: tuple[AttentionItem, ...]
    next_automatic_run: datetime | None
    """When the next automatic task is due; ``None`` without any automatic task."""


@dataclass(frozen=True, slots=True)
class ScheduleFacts:
    last_run_at: datetime | None
    period: timedelta


def next_run(schedules: tuple[ScheduleFacts, ...], now: datetime) -> datetime | None:
    """The earliest moment a task is due; ``now`` when one is already due."""
    moments = [
        now if s.last_run_at is None else max(now, s.last_run_at + s.period) for s in schedules
    ]
    return min(moments, default=None)


def summarise(
    folders: tuple[FolderFacts, ...],
    drives: tuple[DriveFacts, ...],
    schedules: tuple[ScheduleFacts, ...],
    now: datetime,
) -> Overview:
    attention: list[AttentionItem] = []
    for folder in folders:
        if folder.stopped:
            continue  # nothing is expected of a folder no longer followed
        if folder.open_conflicts:
            attention.append(
                AttentionItem(AttentionKind.CONFLICT, folder.name, folder.open_conflicts)
            )
        if folder.last_done_at is None:
            attention.append(AttentionItem(AttentionKind.NEVER_DONE, folder.name))
        elif folder.last_run_failed:
            attention.append(AttentionItem(AttentionKind.LAST_RUN_FAILED, folder.name))
    statuses: list[DriveStatus] = []
    for drive in drives:
        level = None
        if drive.mount_point is not None and drive.capacity_bytes and drive.free_bytes is not None:
            level = space_level(drive.capacity_bytes - drive.free_bytes, drive.capacity_bytes)
        statuses.append(DriveStatus(drive, level))
        if drive.damaged_copies:
            attention.append(
                AttentionItem(AttentionKind.DAMAGED_COPIES, drive.label, drive.damaged_copies)
            )
        if level in (SpaceLevel.WARNING, SpaceLevel.CRITICAL):
            attention.append(AttentionItem(AttentionKind.SPACE, drive.label))
    if not any(not folder.stopped for folder in folders):
        protection = Protection.NOTHING
    elif attention:
        protection = Protection.ATTENTION
    else:
        protection = Protection.PROTECTED
    return Overview(
        protection,
        folders,
        tuple(statuses),
        tuple(attention),
        next_run(schedules, now),
    )
