"""SQLite side of integrity checks: copy states and verification history (D04.2)."""

import sqlite3
from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from syncforge.application.errors import CatalogError
from syncforge.application.ports.integrity import CopyToCheck
from syncforge.domain.enums import CopyCheck
from syncforge.domain.identifiers import StoredCopyId, VolumeId
from syncforge.domain.paths import make_relative_path
from syncforge.infrastructure.catalog.database import from_micros, to_micros
from syncforge.infrastructure.catalog.volumes import guarded_transaction

_STATUS = {
    CopyCheck.VERIFIED: "available",
    CopyCheck.DAMAGED: "suspect",
    CopyCheck.MISSING: "missing",
}


class SqliteIntegrityCatalog:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection

    def copies_to_check(self, volume_id: VolumeId) -> list[CopyToCheck]:
        try:
            rows = self._db.execute(
                "SELECT c.id, c.path, v.sha256, v.size_bytes FROM stored_copies c"
                " JOIN file_versions v ON v.id = c.version_id WHERE c.volume_id = ?"
                " ORDER BY c.path",
                (str(volume_id),),
            ).fetchall()
        except sqlite3.Error as error:
            raise CatalogError(f"Could not read the catalog: {error}") from error
        return [
            CopyToCheck(
                StoredCopyId(UUID(str(copy_id))),
                make_relative_path(str(path)),
                str(sha),
                int(str(size)),
            )
            for copy_id, path, sha, size in rows
        ]

    def record_checks(
        self,
        volume_id: VolumeId,
        results: Sequence[tuple[CopyToCheck, CopyCheck]],
        *,
        started_at: datetime,
        finished_at: datetime,
    ) -> None:
        moment = to_micros(finished_at)
        with guarded_transaction(self._db):
            for copy, check in results:
                self._db.execute(
                    "UPDATE stored_copies SET status = ?, last_verified_at = ? WHERE id = ?",
                    (_STATUS[check], moment, str(copy.copy_id)),
                )
            counts = {check: sum(1 for _, c in results if c is check) for check in CopyCheck}
            self._db.execute(
                "INSERT INTO verifications"
                " (volume_id, started_at, finished_at, verified, damaged, missing)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    str(volume_id),
                    to_micros(started_at),
                    moment,
                    counts[CopyCheck.VERIFIED],
                    counts[CopyCheck.DAMAGED],
                    counts[CopyCheck.MISSING],
                ),
            )

    def problems(self, volume_id: VolumeId) -> list[tuple[str, str]]:
        """(path, status) of every copy last found damaged or missing."""
        rows = self._db.execute(
            "SELECT path, status FROM stored_copies WHERE volume_id = ? AND status <> 'available'"
            " ORDER BY path",
            (str(volume_id),),
        ).fetchall()
        return [(str(p), str(s)) for p, s in rows]

    def last_verification(self, volume_id: VolumeId) -> datetime | None:
        row = self._db.execute(
            "SELECT max(finished_at) FROM verifications WHERE volume_id = ?", (str(volume_id),)
        ).fetchone()
        return None if row is None or row[0] is None else from_micros(int(row[0]))
