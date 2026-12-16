"""The Rapports page: a summary of a period, and the person's decisions (UI-25, UI-26;
D09.6, D09-j). Pure: built from the history, the protected data and the drives.
"""

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum

from syncforge.application.drives import DrivesView
from syncforge.application.history import EventKind, HistoryEvent, Outcome, Period
from syncforge.application.protected import LEVELS_IN_ORDER, FolderProtection, Level
from syncforge.domain.retention import RetentionPolicy


class DecisionKind(StrEnum):
    CONFLICT = "conflict"
    DELETIONS = "deletions"
    PROTECT = "protect"
    UNPROTECT = "unprotect"
    RULE_ADDED = "rule_added"
    RULE_REMOVED = "rule_removed"
    STOPPED = "stopped"
    RESUMED = "resumed"
    DRIVE_RENAMED = "drive_renamed"
    CLEANUP = "cleanup"
    AUTOMATIC_ON = "automatic_on"
    AUTOMATIC_OFF = "automatic_off"
    FREQUENCY = "frequency"
    CHECK_FREQUENCY = "check_frequency"
    RETENTION = "retention"
    STARTUP = "startup"


@dataclass(frozen=True, slots=True)
class Decision:
    at: datetime
    kind: DecisionKind
    subject: str
    """The folder, drive or setting concerned."""
    detail: str | None = None
    about_at: datetime | None = None
    """The date of the version concerned (protect, unprotect)."""


def every_text(every: timedelta | None) -> str:
    """Neutral: ``24h``, or ``none`` (by hand)."""
    return "none" if every is None else f"{int(every.total_seconds()) // 3600}h"


def policy_text(policy: RetentionPolicy) -> str:
    """Neutral: ``7d 30d 365d``; ``forever`` for a period without end."""

    def days(span: timedelta) -> str:
        return "forever" if span == timedelta.max else f"{span.days}d"

    return f"{days(policy.keep_all)} {days(policy.daily)} {days(policy.weekly)}"


@dataclass(frozen=True, slots=True)
class FolderActivity:
    name: str
    kind: EventKind
    runs: int = 0
    copied: int = 0
    bytes_copied: int = 0
    failed_runs: int = 0
    problems: int = 0
    """Files not copied (errors, files changing while read)."""
    last_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class DriveActivity:
    label: str
    checks: int = 0
    damaged: int = 0
    """Damaged or missing copies found by the checks of the period."""
    deleted_versions: int = 0
    used_ratio: float | None = None
    free_bytes: int | None = None
    connected: bool = False


@dataclass(frozen=True, slots=True)
class PeriodReport:
    period: Period
    start: datetime | None
    made_at: datetime
    protection: tuple[tuple[Level, int], ...]
    """Files of the followed folders in each category, now."""
    excluded: int
    folders: tuple[FolderActivity, ...]
    drives: tuple[DriveActivity, ...]
    restored: int
    restores: int
    conflicts_decided: int
    problems: tuple[HistoryEvent, ...]
    """What went wrong in the period, most recent first (the report's detail, UI-26)."""
    decisions: tuple[Decision, ...] = field(default=())

    def files(self, level: Level) -> int:
        return dict(self.protection).get(level, 0)

    @property
    def all_files(self) -> int:
        return sum(n for _, n in self.protection)


_COPY_KINDS = (EventKind.BACKUP, EventKind.MIRROR, EventKind.SYNC)
_COPIED_KEYS = ("copied", "to_key", "to_pc", "moved")
_PROBLEM_KEYS = ("error", "unstable", "failed")


def summarise(
    period: Period,
    start: datetime | None,
    made_at: datetime,
    events: Sequence[HistoryEvent],
    folders: Iterable[FolderProtection],
    drives: DrivesView | None,
    decisions: Sequence[Decision],
) -> PeriodReport:
    followed = list(folders)
    protection = tuple(
        (level, sum(folder.count(level) for folder in followed)) for level in LEVELS_IN_ORDER
    )
    activity: dict[tuple[EventKind, str], FolderActivity] = {}
    for event in sorted(events, key=lambda e: e.at):
        if event.kind not in _COPY_KINDS:
            continue
        key = (event.kind, event.subject)
        old = activity.get(key, FolderActivity(event.subject, event.kind))
        failed = event.outcome in (Outcome.FAILED, Outcome.PROBLEMS)  # stopped: not failed
        activity[key] = FolderActivity(
            old.name,
            old.kind,
            old.runs + 1,
            old.copied + sum(event.count(k) for k in _COPIED_KEYS),
            old.bytes_copied + event.bytes_copied,
            old.failed_runs + (1 if failed else 0),
            old.problems + sum(event.count(k) for k in _PROBLEM_KEYS),
            event.at,
        )
    checks: dict[str, list[HistoryEvent]] = {}
    cleanups: dict[str, int] = {}
    for event in events:
        if event.kind is EventKind.CHECK:
            checks.setdefault(event.subject, []).append(event)
        elif event.kind is EventKind.CLEANUP:
            cleanups[event.subject] = cleanups.get(event.subject, 0) + event.count("deleted")
    drive_lines: list[DriveActivity] = []
    known = {} if drives is None else {d.record.label: d for d in drives.drives}
    for name in sorted(set(known) | set(checks) | set(cleanups), key=str.casefold):
        detail = known.get(name)
        found = checks.get(name, [])
        capacity = None if detail is None else detail.record.capacity_bytes
        used = None if detail is None else detail.used_bytes
        drive_lines.append(
            DriveActivity(
                name,
                len(found),
                sum(e.count("damaged") + e.count("missing") for e in found),
                cleanups.get(name, 0),
                used_ratio(used, capacity),
                None if detail is None else detail.record.free_bytes,
                detail is not None and detail.record.mount_point is not None,
            )
        )
    restores = [e for e in events if e.kind is EventKind.RESTORE]
    return PeriodReport(
        period=period,
        start=start,
        made_at=made_at,
        protection=protection,
        excluded=sum(folder.excluded for folder in followed),
        folders=tuple(sorted(activity.values(), key=lambda a: a.name.casefold())),
        drives=tuple(drive_lines),
        restored=sum(e.count("restored") for e in restores),
        restores=len(restores),
        conflicts_decided=sum(1 for e in events if e.kind is EventKind.CONFLICT),
        problems=tuple(
            sorted((e for e in events if e.has_problems), key=lambda e: e.at, reverse=True)
        ),
        decisions=tuple(decisions),
    )


def used_ratio(used: int | None, capacity: int | None) -> float | None:
    """``None`` when unknown, or when the figures do not agree (never a wrong %)."""
    if used is None or not capacity or not 0 <= used <= capacity:
        return None
    return used / capacity


def technical(report: PeriodReport) -> str:
    """The JSON report: neutral keys, UTC times."""
    document = {
        "report": "SyncForge period summary",
        "period": str(report.period),
        "start": None if report.start is None else report.start.isoformat(),
        "made_at": report.made_at.isoformat(),
        "protection": {str(level): n for level, n in report.protection},
        "excluded": report.excluded,
        "folders": [
            {
                "name": f.name,
                "kind": str(f.kind),
                "runs": f.runs,
                "copied": f.copied,
                "bytes_copied": f.bytes_copied,
                "failed_runs": f.failed_runs,
                "problems": f.problems,
                "last_at": None if f.last_at is None else f.last_at.isoformat(),
            }
            for f in report.folders
        ],
        "drives": [
            {
                "label": d.label,
                "checks": d.checks,
                "damaged": d.damaged,
                "deleted_versions": d.deleted_versions,
                "used_ratio": d.used_ratio,
                "free_bytes": d.free_bytes,
                "connected": d.connected,
            }
            for d in report.drives
        ],
        "restores": report.restores,
        "restored": report.restored,
        "conflicts_decided": report.conflicts_decided,
        "problems": [
            {
                "at": e.at.isoformat(),
                "kind": str(e.kind),
                "subject": e.subject,
                "outcome": str(e.outcome),
                "counts": dict(e.counts),
                "note": e.note,
            }
            for e in report.problems
        ],
        "decisions": [
            {
                "at": d.at.isoformat(),
                "kind": str(d.kind),
                "subject": d.subject,
                "detail": d.detail,
                "about_at": None if d.about_at is None else d.about_at.isoformat(),
            }
            for d in report.decisions
        ],
    }
    return json.dumps(document, ensure_ascii=False, indent=2)
