"""SQLite journal of restores: one operation, one item per file (D08.8)."""

import sqlite3
from datetime import datetime

from syncforge.application.errors import InvalidOperationError
from syncforge.domain.enums import OperationStatus
from syncforge.domain.identifiers import BackupSetId, OperationId, new_operation_id
from syncforge.domain.restores import RestoredItem
from syncforge.infrastructure.catalog.database import to_micros
from syncforge.infrastructure.catalog.volumes import guarded_transaction


class SqliteRestoreLog:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection

    def begin_restore(self, set_id: BackupSetId | None, *, at: datetime) -> OperationId:
        operation_id = new_operation_id()
        moment = to_micros(at)
        with guarded_transaction(self._db):
            self._db.execute(
                "UPDATE operations SET status = 'failed', finished_at = ?,"
                " note = 'Interrupted: SyncForge stopped during this restore.'"
                " WHERE kind = 'restore' AND status = 'running'",
                (moment,),
            )
            self._db.execute(
                "INSERT INTO operations (id, kind, set_id, started_at, status)"
                " VALUES (?, 'restore', ?, ?, 'running')",
                (str(operation_id), None if set_id is None else str(set_id), moment),
            )
        return operation_id

    def record_restored(self, operation_id: OperationId, item: RestoredItem) -> None:
        reason = item.reason
        if item.protection is not None:
            note = f"previous file kept as {item.protection}"
            reason = note if reason is None else f"{reason}; {note}"
        with guarded_transaction(self._db):
            self._running(operation_id)
            self._db.execute(
                "INSERT INTO operation_items (operation_id, path, status, bytes_copied, reason)"
                " VALUES (?, ?, ?, ?, ?)",
                (str(operation_id), str(item.target), str(item.status), item.bytes_written, reason),
            )

    def finish_restore(
        self, operation_id: OperationId, status: OperationStatus, *, at: datetime, note: str | None
    ) -> None:
        if status is OperationStatus.RUNNING:
            raise InvalidOperationError("A finished restore needs a final status.")
        with guarded_transaction(self._db):
            self._running(operation_id)
            self._db.execute(
                "UPDATE operations SET status = ?, finished_at = ?, note = ? WHERE id = ?",
                (str(status), to_micros(at), note, str(operation_id)),
            )

    def items(self, operation_id: OperationId) -> list[tuple[str, str, str | None]]:
        rows = self._db.execute(
            "SELECT path, status, reason FROM operation_items WHERE operation_id = ? ORDER BY id",
            (str(operation_id),),
        ).fetchall()
        return [(str(p), str(s), None if r is None else str(r)) for p, s, r in rows]

    def status(self, operation_id: OperationId) -> OperationStatus | None:
        row = self._db.execute(
            "SELECT status FROM operations WHERE id = ?", (str(operation_id),)
        ).fetchone()
        return None if row is None else OperationStatus(str(row[0]))

    def _running(self, operation_id: OperationId) -> None:
        row = self._db.execute(
            "SELECT kind, status FROM operations WHERE id = ?", (str(operation_id),)
        ).fetchone()
        if row is None or tuple(row) != ("restore", "running"):
            raise InvalidOperationError("This restore is not running.")
