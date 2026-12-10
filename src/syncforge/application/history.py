"""What SyncForge did, for the History page (D09.6): pure choices, no input or output.

The catalog is read by ``infrastructure.history``; the wording is in the desktop
``texts`` module. Here: the shape of an event, the periods, the filters, the
grouping of runs that changed nothing, and the technical (JSON) report.
"""

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum


class EventKind(StrEnum):
    BACKUP = "backup"
    MIRROR = "mirror"
    SYNC = "sync"
    RESTORE = "restore"
    CONFLICT = "conflict"
    CHECK = "check"
    CLEANUP = "cleanup"
    DRIVE = "drive"


class Outcome(StrEnum):
    DONE = "done"
    PROBLEMS = "problems"
    FAILED = "failed"
    CANCELLED = "cancelled"
    RUNNING = "running"
    """Still running, or stopped without saying so: shown as such, never as done."""


class Period(StrEnum):
    WEEK = "week"
    MONTH = "month"
    YEAR = "year"
    ALL = "all"


DEFAULT_PERIOD = Period.MONTH
"""30 days at the opening of the page (owner's choice, 2026-12-09)."""

_DAYS = {Period.WEEK: 7, Period.MONTH: 30, Period.YEAR: 365}

PROBLEM_COUNTS = frozenset({"error", "unstable", "blocked", "failed", "damaged", "missing"})
"""Counted items that mean something went wrong."""

QUIET_COUNTS = frozenset({"unchanged", "identical", "verified", "kept"})
"""Counted items that mean nothing had to change. ``kept``: a file deleted from the
computer whose copy stays on the drive; said again at every backup (lab of 09 e)."""


@dataclass(frozen=True, slots=True)
class HistoryEvent:
    ref: str
    """Stable reference, to ask for the details: ``kind:identifier``."""
    at: datetime
    kind: EventKind
    subject: str
    """The folder, synchronisation or drive concerned."""
    outcome: Outcome
    counts: tuple[tuple[str, int], ...] = ()
    """Neutral keys (``copied``, ``to_key``, ``damaged``…) and their numbers."""
    bytes_copied: int = 0
    note: str | None = None
    detail: str | None = None
    """A file path (conflict) or a choice (``pc``, ``key``, ``both``; ``enrolled``…)."""

    def count(self, key: str) -> int:
        return sum(n for k, n in self.counts if k == key)

    @property
    def has_problems(self) -> bool:
        return self.outcome in (Outcome.PROBLEMS, Outcome.FAILED, Outcome.RUNNING) or any(
            n for k, n in self.counts if k in PROBLEM_COUNTS
        )

    @property
    def quiet(self) -> bool:
        """A backup, mirror or synchronisation that went well and changed nothing."""
        return (
            self.kind in (EventKind.BACKUP, EventKind.MIRROR, EventKind.SYNC)
            and self.outcome is Outcome.DONE
            and all(k in QUIET_COUNTS for k, n in self.counts if n)
        )


@dataclass(frozen=True, slots=True)
class QuietRuns:
    """Several runs in a row that changed nothing, shown as one line."""

    events: tuple[HistoryEvent, ...]

    @property
    def first(self) -> datetime:
        return min(e.at for e in self.events)

    @property
    def last(self) -> datetime:
        return max(e.at for e in self.events)

    @property
    def subjects(self) -> list[str]:
        return sorted({e.subject for e in self.events})


type HistoryLine = HistoryEvent | QuietRuns


@dataclass(frozen=True, slots=True)
class DetailLine:
    path: str
    what: str
    """Neutral key: an item status (``copied``) or a sync action (``to_key``)."""
    done: bool = True
    note: str | None = None


@dataclass(frozen=True, slots=True)
class Details:
    lines: tuple[DetailLine, ...] = ()
    total: int = 0
    """All the lines in the catalog; ``lines`` may stop before (``DETAILS_LIMIT``)."""
    hidden_unchanged: int = 0
    """Files looked at and left as they were: counted, not listed."""


DETAILS_LIMIT = 500


def start_of(period: Period, now: datetime) -> datetime | None:
    days = _DAYS.get(period)
    return None if days is None else now - timedelta(days=days)


def select(
    events: Iterable[HistoryEvent],
    *,
    since: datetime | None = None,
    kind: EventKind | None = None,
    subject: str | None = None,
    problems_only: bool = False,
) -> list[HistoryEvent]:
    """The events kept by the filters, most recent first."""
    kept = [
        e
        for e in events
        if (since is None or e.at >= since)
        and (kind is None or e.kind is kind)
        and (subject is None or e.subject == subject)
        and (not problems_only or e.has_problems)
    ]
    return sorted(kept, key=lambda e: e.at, reverse=True)


def _newly_deleted(events: Sequence[HistoryEvent]) -> set[str]:
    """Runs that found more files deleted from the computer than the run before.

    A copy kept on the drive is not a change, so later runs stay quiet; but the run
    that first notices a deletion is news (lab of 09 h). Only a run whose previous run
    is in ``events`` (newest first) can tell: the oldest one shown stays as it is.
    """
    seen: dict[str, int] = {}
    news: set[str] = set()
    for event in reversed(events):
        if event.kind not in (EventKind.BACKUP, EventKind.MIRROR):
            continue
        kept = dict(event.counts).get("kept", 0)
        if event.subject in seen and kept > seen[event.subject]:
            news.add(event.ref)
        seen[event.subject] = kept
    return news


def group_quiet(events: Sequence[HistoryEvent]) -> list[HistoryLine]:
    """Runs in a row that changed nothing become one line; a single one stays as it is."""
    lines: list[HistoryLine] = []
    run: list[HistoryEvent] = []
    news = _newly_deleted(events)

    def close() -> None:
        if len(run) >= 2:
            lines.append(QuietRuns(tuple(run)))
        else:
            lines.extend(run)
        run.clear()

    for event in events:
        if event.quiet and event.ref not in news:
            run.append(event)
        else:
            close()
            lines.append(event)
    close()
    return lines


def subjects(events: Iterable[HistoryEvent]) -> list[str]:
    return sorted({e.subject for e in events}, key=str.casefold)


def clusters(times: Sequence[datetime], gap: timedelta) -> list[list[int]]:
    """Indexes of ``times`` (in increasing order) grouped when less than ``gap`` apart."""
    groups: list[list[int]] = []
    for index, moment in enumerate(times):
        if groups and moment - times[groups[-1][-1]] < gap:
            groups[-1].append(index)
        else:
            groups.append([index])
    return groups


def technical_report(
    events: Sequence[HistoryEvent], details: dict[str, Details], *, made_at: datetime
) -> str:
    """The JSON report: neutral keys, UTC times, every event and the details asked for."""

    def event(e: HistoryEvent) -> dict[str, object]:
        item: dict[str, object] = {
            "at": e.at.isoformat(),
            "kind": str(e.kind),
            "subject": e.subject,
            "outcome": str(e.outcome),
            "counts": dict(e.counts),
            "bytes_copied": e.bytes_copied,
            "note": e.note,
            "detail": e.detail,
        }
        found = details.get(e.ref)
        if found is not None:
            item["files"] = [
                {"path": d.path, "what": d.what, "done": d.done, "note": d.note}
                for d in found.lines
            ]
            item["files_total"] = found.total
        return item

    document = {
        "report": "SyncForge history",
        "made_at": made_at.isoformat(),
        "events": [event(e) for e in events],
    }
    return json.dumps(document, ensure_ascii=False, indent=2)
