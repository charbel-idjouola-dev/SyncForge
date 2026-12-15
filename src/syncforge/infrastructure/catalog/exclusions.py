"""Exclusion rules of backups and mirrors (catalog v11, milestone 09 i)."""

import sqlite3
from datetime import datetime

from syncforge.application.exclusions import normalise
from syncforge.domain.identifiers import BackupSetId
from syncforge.infrastructure.catalog.database import to_micros
from syncforge.infrastructure.catalog.volumes import guarded_transaction


class SqliteExclusions:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection

    def rules(self, set_id: BackupSetId) -> tuple[str, ...]:
        rows = self._db.execute(
            "SELECT pattern FROM exclusion_rules WHERE set_id = ? ORDER BY rowid",
            (str(set_id),),
        )
        return tuple(str(pattern) for (pattern,) in rows)

    def add(self, set_id: BackupSetId, text: str, *, at: datetime) -> str:
        """Add a rule (normalised); adding it twice changes nothing."""
        rule = normalise(text)
        with guarded_transaction(self._db):
            self._db.execute(
                "INSERT INTO exclusion_rules (set_id, pattern, created_at) VALUES (?, ?, ?)"
                " ON CONFLICT (set_id, pattern) DO NOTHING",
                (str(set_id), rule, to_micros(at)),
            )
        return rule

    def remove(self, set_id: BackupSetId, rule: str) -> None:
        with guarded_transaction(self._db):
            self._db.execute(
                "DELETE FROM exclusion_rules WHERE set_id = ? AND pattern = ?",
                (str(set_id), rule),
            )
