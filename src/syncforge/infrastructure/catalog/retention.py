"""SQLite implementation of ``RetentionCatalog``, plus version protection (D03.5).

A copy moved to a mirror's trash (``retired_at`` set) is never current, and its
age counts from the moment it was put in the trash (D02-b).
"""

import sqlite3
from datetime import datetime
from uuid import UUID

from syncforge.application.errors import CatalogError, InvalidOperationError
from syncforge.domain.identifiers import FileId, FileVersionId, StoredCopyId, VolumeId
from syncforge.domain.paths import make_relative_path
from syncforge.domain.retention import StoredVersion
from syncforge.infrastructure.catalog.database import from_micros, to_micros
from syncforge.infrastructure.catalog.volumes import guarded_transaction

_CURRENT = (
    "(SELECT l.id FROM file_versions l WHERE l.file_id = v.file_id"
    " ORDER BY l.created_at DESC, l.rowid DESC LIMIT 1)"
)
_SELECT = (
    "SELECT c.id, v.file_id, v.id, c.path, v.size_bytes, v.sha256,"
    " COALESCE(c.retired_at, v.created_at),"
    f" c.retired_at IS NULL AND v.id = {_CURRENT}, p.version_id IS NOT NULL"
    " FROM stored_copies c JOIN file_versions v ON v.id = c.version_id"
    " LEFT JOIN protected_versions p ON p.version_id = v.id"
    " WHERE c.volume_id = ? AND c.status = 'available'"
)


def _version(row: tuple[object, ...]) -> StoredVersion:
    copy_id, file_id, version_id, path, size, sha256, created, current, protected = row
    return StoredVersion(
        copy_id=StoredCopyId(UUID(str(copy_id))),
        file_id=FileId(UUID(str(file_id))),
        version_id=FileVersionId(UUID(str(version_id))),
        path=make_relative_path(str(path)),
        size_bytes=int(str(size)),
        sha256=str(sha256),
        backed_up_at=from_micros(int(str(created))),
        current=bool(current),
        protected=bool(protected),
    )


class SqliteRetentionCatalog:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection

    def stored_versions(self, volume_id: VolumeId) -> list[StoredVersion]:
        return self._query(f"{_SELECT} ORDER BY v.created_at, c.path", (str(volume_id),))

    def versions_of_file(self, volume_id: VolumeId, file_id: FileId) -> list[StoredVersion]:
        """Copies of one file on a volume, oldest first."""
        return self._query(
            f"{_SELECT} AND v.file_id = ? ORDER BY v.created_at, v.rowid",
            (str(volume_id), str(file_id)),
        )

    def protect(self, version_id: FileVersionId, *, at: datetime, note: str | None) -> bool:
        """Protect a version; ``False`` if it already was."""
        with guarded_transaction(self._db):
            cursor = self._db.execute(
                "INSERT OR IGNORE INTO protected_versions (version_id, protected_at, note)"
                " VALUES (?, ?, ?)",
                (str(version_id), to_micros(at), note),
            )
            return cursor.rowcount == 1

    def unprotect(self, version_id: FileVersionId) -> bool:
        """Remove a protection explicitly; ``False`` if the version was not protected."""
        with guarded_transaction(self._db):
            cursor = self._db.execute(
                "DELETE FROM protected_versions WHERE version_id = ?", (str(version_id),)
            )
            return cursor.rowcount == 1

    def record_deletion(
        self, volume_id: VolumeId, copy: StoredVersion, *, at: datetime, reason: str
    ) -> None:
        with guarded_transaction(self._db):
            row = self._db.execute(
                f"{_SELECT} AND c.id = ?", (str(volume_id), str(copy.copy_id))
            ).fetchone()
            if row is None:
                raise InvalidOperationError(f"{copy.path} is no longer an available copy.")
            fresh = _version(row)
            if fresh.current or fresh.protected:
                raise InvalidOperationError(f"{copy.path} became current or protected.")
            self._db.execute("DELETE FROM stored_copies WHERE id = ?", (str(copy.copy_id),))
            self._db.execute(
                "INSERT INTO copy_deletions"
                " (volume_id, version_id, path, size_bytes, sha256, deleted_at, reason)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    str(volume_id),
                    str(fresh.version_id),
                    str(fresh.path),
                    fresh.size_bytes,
                    fresh.sha256,
                    to_micros(at),
                    reason,
                ),
            )

    def deletions(self, volume_id: VolumeId) -> list[tuple[str, int, str]]:
        """(path, size, reason) of every deleted copy of a volume, oldest first."""
        rows = self._db.execute(
            "SELECT path, size_bytes, reason FROM copy_deletions WHERE volume_id = ? ORDER BY id",
            (str(volume_id),),
        ).fetchall()
        return [(str(p), int(s), str(r)) for p, s, r in rows]

    def _query(self, sql: str, parameters: tuple[object, ...]) -> list[StoredVersion]:
        try:
            return [_version(row) for row in self._db.execute(sql, parameters).fetchall()]
        except sqlite3.Error as error:
            raise CatalogError(f"Could not read the catalog: {error}") from error
