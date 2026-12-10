"""Which protections are stopped (catalog v10, milestone 09 g).

A stopped backup, mirror or synchronisation is no longer copied, by the application,
the lab or an automatic task; its copies stay on the drive, restorable, and its
history stays. Resuming removes the mark. Nothing else is changed.
"""

import sqlite3
from datetime import datetime
from uuid import UUID

from syncforge.application.errors import InvalidOperationError
from syncforge.infrastructure.catalog.database import from_micros, to_micros
from syncforge.infrastructure.catalog.volumes import guarded_transaction


class SqliteFollowing:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection

    def stop(self, protection_id: UUID, kind: str, *, at: datetime) -> None:
        if kind not in ("set", "pair"):
            raise InvalidOperationError(f"Unknown kind of protection: {kind}")
        with guarded_transaction(self._db):
            self._db.execute(
                "INSERT INTO stopped_protections (protection_id, kind, stopped_at)"
                " VALUES (?, ?, ?) ON CONFLICT (protection_id) DO NOTHING",
                (str(protection_id), kind, to_micros(at)),
            )

    def resume(self, protection_id: UUID) -> None:
        with guarded_transaction(self._db):
            self._db.execute(
                "DELETE FROM stopped_protections WHERE protection_id = ?", (str(protection_id),)
            )

    def stopped(self) -> dict[UUID, datetime]:
        """Every stopped protection and when it was stopped."""
        return {
            UUID(str(identifier)): from_micros(int(at))
            for identifier, at in self._db.execute(
                "SELECT protection_id, stopped_at FROM stopped_protections"
            )
        }

    def is_stopped(self, protection_id: UUID) -> bool:
        row = self._db.execute(
            "SELECT 1 FROM stopped_protections WHERE protection_id = ?", (str(protection_id),)
        ).fetchone()
        return row is not None
