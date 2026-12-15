"""SQLite storage of automatic tasks (D07.3)."""

import sqlite3
from datetime import datetime, timedelta
from uuid import UUID

from syncforge.application.errors import CatalogError, EntryNotFoundError
from syncforge.domain.enums import ScheduleKind
from syncforge.domain.identifiers import BackupSetId, SyncPairId, VolumeId
from syncforge.domain.schedules import Schedule
from syncforge.infrastructure.catalog.database import from_micros, to_micros
from syncforge.infrastructure.catalog.volumes import guarded_transaction

_COLUMNS = "id, kind, set_id, volume_id, period_seconds, last_run_at, last_status, pair_id"


def _schedule(row: tuple[object, ...]) -> Schedule:
    schedule_id, kind, set_id, volume_id, period, last_run, status, pair_id = row
    return Schedule(
        id=int(str(schedule_id)),
        kind=ScheduleKind(str(kind)),
        set_id=None if set_id is None else BackupSetId(UUID(str(set_id))),
        volume_id=VolumeId(UUID(str(volume_id))),
        period=timedelta(seconds=int(str(period))),
        last_run_at=None if last_run is None else from_micros(int(str(last_run))),
        last_status=None if status is None else str(status),
        pair_id=None if pair_id is None else SyncPairId(UUID(str(pair_id))),
    )


class SqliteScheduleCatalog:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection

    def add(
        self,
        kind: ScheduleKind,
        *,
        volume_id: VolumeId,
        period: timedelta,
        at: datetime,
        set_id: BackupSetId | None = None,
        pair_id: SyncPairId | None = None,
    ) -> Schedule:
        Schedule(0, kind, set_id, volume_id, period, None, None, pair_id)  # validates first
        with guarded_transaction(self._db):
            cursor = self._db.execute(
                "INSERT INTO schedules"
                " (kind, set_id, pair_id, volume_id, period_seconds, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    str(kind),
                    None if set_id is None else str(set_id),
                    None if pair_id is None else str(pair_id),
                    str(volume_id),
                    int(period.total_seconds()),
                    to_micros(at),
                ),
            )
            new_id = cursor.lastrowid
        return self.get(int(new_id or 0))

    def get(self, schedule_id: int) -> Schedule:
        row = self._db.execute(
            f"SELECT {_COLUMNS} FROM schedules WHERE id = ?", (schedule_id,)
        ).fetchone()
        if row is None:
            raise EntryNotFoundError(f"No automatic task number {schedule_id}.")
        return _schedule(row)

    def all(self) -> list[Schedule]:
        try:
            rows = self._db.execute(f"SELECT {_COLUMNS} FROM schedules ORDER BY id").fetchall()
        except sqlite3.Error as error:
            raise CatalogError(f"Could not read the catalog: {error}") from error
        return [_schedule(row) for row in rows]

    def remove(self, schedule_id: int) -> None:
        with guarded_transaction(self._db):
            cursor = self._db.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
            if cursor.rowcount != 1:
                raise EntryNotFoundError(f"No automatic task number {schedule_id}.")

    def set_period(self, schedule_id: int, period: timedelta) -> Schedule:
        """Another period; the last run is kept, so the next one is counted from it."""
        current = self.get(schedule_id)
        Schedule(
            0, current.kind, current.set_id, current.volume_id, period, None, None, current.pair_id
        )  # validates first
        with guarded_transaction(self._db):
            self._db.execute(
                "UPDATE schedules SET period_seconds = ? WHERE id = ?",
                (int(period.total_seconds()), schedule_id),
            )
        return self.get(schedule_id)

    def record_run(self, schedule_id: int, *, at: datetime, status: str, done: bool) -> None:
        """``done``: the task did its work and waits for its next period; otherwise it is
        tried again at the next pass (a failed backup is never counted as made)."""
        with guarded_transaction(self._db):
            if done:
                self._db.execute(
                    "UPDATE schedules SET last_run_at = ?, last_status = ? WHERE id = ?",
                    (to_micros(at), status, schedule_id),
                )
            else:
                self._db.execute(
                    "UPDATE schedules SET last_status = ? WHERE id = ?", (status, schedule_id)
                )
