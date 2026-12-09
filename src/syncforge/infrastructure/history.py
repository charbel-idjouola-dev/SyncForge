"""Reads what SyncForge did from the catalog, for the History page (D09.6).

Read only: nothing here changes the catalog, a drive or a file, except the report
the person asks to save.
"""

import sqlite3
from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import syncforge
from syncforge.application.errors import SyncForgeError
from syncforge.application.history import (
    DETAILS_LIMIT,
    DetailLine,
    Details,
    EventKind,
    HistoryEvent,
    Outcome,
    clusters,
)
from syncforge.domain.enums import SyncAction
from syncforge.infrastructure.catalog.database import from_micros, open_catalog, to_micros

CLEANUP_GAP = timedelta(minutes=10)
"""Deletions of one drive less than this apart belong to the same clean-up."""

_OUTCOME = {
    "completed": Outcome.DONE,
    "partial": Outcome.PROBLEMS,
    "failed": Outcome.FAILED,
    "cancelled": Outcome.CANCELLED,
    "running": Outcome.RUNNING,
}

_WAITING = {str(SyncAction.CONFLICT), str(SyncAction.DELETE_ON_KEY), str(SyncAction.DELETE_ON_PC)}


def sync_key(action: str, done: bool) -> str:
    """How a synchronised path is counted: its action, ``waiting`` or ``failed``."""
    if done:
        return action
    return "waiting" if action in _WAITING else "failed"


class NotFound(SyncForgeError):
    pass


class History:
    def __init__(
        self,
        catalog_path: Path,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._catalog_path = catalog_path
        self._clock = clock

    @contextmanager
    def _db(self) -> Generator[sqlite3.Connection]:
        db = open_catalog(self._catalog_path, application_version=syncforge.__version__)
        try:
            yield db
        finally:
            db.close()

    # ----- The list -----------------------------------------------------------------

    def events(self, since: datetime | None = None) -> list[HistoryEvent]:
        """Every event from ``since`` (or the beginning), most recent first."""
        start = 0 if since is None else to_micros(since)
        with self._db() as db:
            found = [
                *self._operations(db, start),
                *self._sync_runs(db, start),
                *self._conflicts(db, start),
                *self._checks(db, start),
                *self._cleanups(db, start),
                *self._drives(db, start),
            ]
        return sorted(found, key=lambda e: e.at, reverse=True)

    def _operations(self, db: sqlite3.Connection, start: int) -> list[HistoryEvent]:
        counts: dict[str, list[tuple[str, int]]] = {}
        sizes: dict[str, int] = {}
        for op, status, number, copied in db.execute(
            "SELECT i.operation_id, i.status, count(*), sum(i.bytes_copied)"
            " FROM operation_items i JOIN operations o ON o.id = i.operation_id"
            " WHERE o.started_at >= ? GROUP BY i.operation_id, i.status ORDER BY i.status",
            (start,),
        ):
            counts.setdefault(str(op), []).append((str(status), int(number)))
            sizes[str(op)] = sizes.get(str(op), 0) + int(copied or 0)
        events: list[HistoryEvent] = []
        for op, kind, started, status, note, name, policy in db.execute(
            "SELECT o.id, o.kind, o.started_at, o.status, o.note, s.name, s.policy"
            " FROM operations o LEFT JOIN backup_sets s ON s.id = o.set_id"
            " WHERE o.started_at >= ?",
            (start,),
        ):
            if kind == "restore":
                what = EventKind.RESTORE
            else:
                what = EventKind.MIRROR if policy == "mirror" else EventKind.BACKUP
            events.append(
                HistoryEvent(
                    ref=f"op:{op}",
                    at=from_micros(int(started)),
                    kind=what,
                    subject=str(name) if name is not None else "?",
                    outcome=_OUTCOME[str(status)],
                    counts=tuple(counts.get(str(op), ())),
                    bytes_copied=sizes.get(str(op), 0),
                    note=None if note is None else str(note),
                )
            )
        return events

    def _sync_runs(self, db: sqlite3.Connection, start: int) -> list[HistoryEvent]:
        counts: dict[str, dict[str, int]] = {}
        for run, action, done, number in db.execute(
            "SELECT i.run_id, i.action, i.done, count(*)"
            " FROM sync_run_items i JOIN sync_runs r ON r.id = i.run_id"
            " WHERE r.started_at >= ? GROUP BY i.run_id, i.action, i.done",
            (start,),
        ):
            key = sync_key(str(action), bool(done))
            per_run = counts.setdefault(str(run), {})
            per_run[key] = per_run.get(key, 0) + int(number)
        return [
            HistoryEvent(
                ref=f"sync:{run}",
                at=from_micros(int(started)),
                kind=EventKind.SYNC,
                subject=str(name),
                outcome=_OUTCOME[str(status)],
                counts=tuple(sorted(counts.get(str(run), {}).items())),
                bytes_copied=int(copied),
                note=None if note is None else str(note),
            )
            for run, started, status, copied, note, name in db.execute(
                "SELECT r.id, r.started_at, r.status, r.bytes_copied, r.note, p.name"
                " FROM sync_runs r JOIN sync_pairs p ON p.id = r.pair_id"
                " WHERE r.started_at >= ?",
                (start,),
            )
        ]

    def _conflicts(self, db: sqlite3.Connection, start: int) -> list[HistoryEvent]:
        return [
            HistoryEvent(
                ref=f"conflict:{conflict}",
                at=from_micros(int(resolved)),
                kind=EventKind.CONFLICT,
                subject=str(name),
                outcome=Outcome.DONE,
                note=str(path),
                detail=str(resolution),
            )
            for conflict, path, resolution, resolved, name in db.execute(
                "SELECT c.id, c.path, c.resolution, c.resolved_at, p.name"
                " FROM sync_conflicts c JOIN sync_pairs p ON p.id = c.pair_id"
                " WHERE c.resolution IS NOT NULL AND c.resolution <> 'superseded'"
                " AND c.resolved_at >= ?",
                (start,),
            )
        ]

    def _checks(self, db: sqlite3.Connection, start: int) -> list[HistoryEvent]:
        return [
            HistoryEvent(
                ref=f"check:{check}",
                at=from_micros(int(finished)),
                kind=EventKind.CHECK,
                subject=str(label),
                outcome=Outcome.PROBLEMS if damaged or missing else Outcome.DONE,
                counts=(
                    ("verified", int(verified)),
                    ("damaged", int(damaged)),
                    ("missing", int(missing)),
                ),
            )
            for check, finished, verified, damaged, missing, label in db.execute(
                "SELECT c.id, c.finished_at, c.verified, c.damaged, c.missing, v.label"
                " FROM verifications c JOIN volumes v ON v.id = c.volume_id"
                " WHERE c.finished_at >= ?",
                (start,),
            )
        ]

    def _cleanups(self, db: sqlite3.Connection, start: int) -> list[HistoryEvent]:
        rows = db.execute(
            "SELECT d.volume_id, v.label, d.deleted_at, d.size_bytes"
            " FROM copy_deletions d JOIN volumes v ON v.id = d.volume_id"
            " WHERE d.deleted_at >= ? ORDER BY d.volume_id, d.deleted_at, d.id",
            (start,),
        ).fetchall()
        by_volume: dict[str, list[tuple[str, int, int]]] = {}
        for volume, label, deleted, size in rows:
            by_volume.setdefault(str(volume), []).append((str(label), int(deleted), int(size)))
        events: list[HistoryEvent] = []
        for volume, deletions in by_volume.items():
            times = [from_micros(at) for _, at, _ in deletions]
            for group in clusters(times, CLEANUP_GAP):
                first, last = deletions[group[0]][1], deletions[group[-1]][1]
                events.append(
                    HistoryEvent(
                        ref=f"cleanup:{volume}:{first}:{last}",
                        at=times[group[0]],
                        kind=EventKind.CLEANUP,
                        subject=deletions[group[0]][0],
                        outcome=Outcome.DONE,
                        counts=(("deleted", len(group)),),
                        bytes_copied=sum(deletions[i][2] for i in group),
                    )
                )
        return events

    def _drives(self, db: sqlite3.Connection, start: int) -> list[HistoryEvent]:
        return [
            HistoryEvent(
                ref=f"drive:{event}",
                at=from_micros(int(occurred)),
                kind=EventKind.DRIVE,
                subject=str(label),
                outcome=Outcome.DONE,
                detail=str(kind),
            )
            for event, occurred, kind, label in db.execute(
                "SELECT e.id, e.occurred_at, e.kind, v.label"
                " FROM volume_events e JOIN volumes v ON v.id = e.volume_id"
                " WHERE e.kind IN ('enrolled', 'label_changed') AND e.occurred_at >= ?",
                (start,),
            )
        ]

    # ----- The details of one event ---------------------------------------------------

    def details(self, ref: str) -> Details:
        kind, _, key = ref.partition(":")
        with self._db() as db:
            match kind:
                case "op":
                    return self._operation_details(db, key)
                case "sync":
                    return self._sync_details(db, key)
                case "cleanup":
                    return self._cleanup_details(db, key)
                case _:
                    return Details()

    def _operation_details(self, db: sqlite3.Connection, op: str) -> Details:
        unchanged = int(
            db.execute(
                "SELECT count(*) FROM operation_items WHERE operation_id = ?"
                " AND status IN ('unchanged', 'identical')",
                (op,),
            ).fetchone()[0]
        )
        where = (
            " FROM operation_items WHERE operation_id = ?"
            " AND status NOT IN ('unchanged', 'identical')"
        )
        total = int(db.execute(f"SELECT count(*){where}", (op,)).fetchone()[0])
        lines = tuple(
            DetailLine(str(path), str(status), True, None if reason is None else str(reason))
            for path, status, reason in db.execute(
                f"SELECT path, status, reason{where} ORDER BY path, id LIMIT ?",
                (op, DETAILS_LIMIT),
            )
        )
        return Details(lines, total, unchanged)

    def _sync_details(self, db: sqlite3.Connection, run: str) -> Details:
        total = int(
            db.execute("SELECT count(*) FROM sync_run_items WHERE run_id = ?", (run,)).fetchone()[0]
        )
        lines = tuple(
            DetailLine(str(path), str(action), bool(done), None if note is None else str(note))
            for path, action, done, note in db.execute(
                "SELECT path, action, done, note FROM sync_run_items WHERE run_id = ?"
                " ORDER BY path, id LIMIT ?",
                (run, DETAILS_LIMIT),
            )
        )
        return Details(lines, total)

    def _cleanup_details(self, db: sqlite3.Connection, key: str) -> Details:
        volume, first, last = key.split(":")
        where = " FROM copy_deletions WHERE volume_id = ? AND deleted_at BETWEEN ? AND ?"
        parameters = (volume, int(first), int(last))
        total = int(db.execute(f"SELECT count(*){where}", parameters).fetchone()[0])
        lines = tuple(
            DetailLine(str(path), "deleted", True, str(reason))
            for path, reason in db.execute(
                f"SELECT path, reason{where} ORDER BY path LIMIT ?",
                (*parameters, DETAILS_LIMIT),
            )
        )
        return Details(lines, total)

    # ----- Saving a report ------------------------------------------------------------

    def save_report(self, destination: Path, text: str) -> Path:
        """Write the report the person asked for; never over a folder."""
        if destination.is_dir():
            raise NotFound(f"{destination} is a folder.")
        destination.write_text(text, encoding="utf-8")
        return destination
