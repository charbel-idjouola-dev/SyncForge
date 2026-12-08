"""SQLite implementation of ``ScanCatalog``."""

import sqlite3
from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from syncforge.application.errors import CatalogError, InvalidOperationError
from syncforge.domain.enums import HashSource, ScanStatus, ScanVerdict
from syncforge.domain.identifiers import FileId, FileVersionId, ScanId, VolumeId, new_scan_id
from syncforge.domain.paths import RelativePath, make_relative_path
from syncforge.domain.scans import FileObservation, NewVersion
from syncforge.infrastructure.catalog.database import to_micros
from syncforge.infrastructure.catalog.volumes import guarded_transaction

_OBSERVATION_COLUMNS = (
    "path, verdict, size_bytes, modified_time_ns, sha256, hash_source, file_id, version_id,"
    " moved_from, note"
)


def _optional_text(value: object) -> str | None:
    return None if value is None else str(value)


def _optional_int(value: object) -> int | None:
    return None if value is None else int(str(value))


def _observation(row: tuple[object, ...]) -> FileObservation:
    path, verdict, size, mtime, sha, source, file_id, version_id, moved_from, note = row
    return FileObservation(
        path=make_relative_path(str(path)),
        verdict=ScanVerdict(str(verdict)),
        size_bytes=_optional_int(size),
        modified_time_ns=_optional_int(mtime),
        sha256=_optional_text(sha),
        hash_source=None if source is None else HashSource(str(source)),
        file_id=None if file_id is None else FileId(UUID(str(file_id))),
        version_id=None if version_id is None else FileVersionId(UUID(str(version_id))),
        moved_from=None if moved_from is None else make_relative_path(str(moved_from)),
        note=_optional_text(note),
    )


class SqliteScanCatalog:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection

    def begin_scan(self, volume_id: VolumeId, root: RelativePath, *, at: datetime) -> ScanId:
        scan_id = new_scan_id()
        moment = to_micros(at)
        with guarded_transaction(self._db):
            self._db.execute(
                "UPDATE scans SET status = 'interrupted', finished_at = ?"
                " WHERE volume_id = ? AND root_path = ? AND status = 'running'",
                (moment, str(volume_id), str(root)),
            )
            self._db.execute(
                "INSERT INTO scans (id, volume_id, root_path, started_at, status)"
                " VALUES (?, ?, ?, ?, 'running')",
                (str(scan_id), str(volume_id), str(root), moment),
            )
        return scan_id

    def reference(
        self, volume_id: VolumeId, root: RelativePath
    ) -> dict[RelativePath, FileObservation]:
        try:
            row = self._db.execute(
                "SELECT id FROM scans"
                " WHERE volume_id = ? AND root_path = ? AND status = 'completed'"
                " ORDER BY finished_at DESC, started_at DESC LIMIT 1",
                (str(volume_id), str(root)),
            ).fetchone()
            if row is None:
                return {}
            rows = self._db.execute(
                f"SELECT {_OBSERVATION_COLUMNS} FROM file_observations WHERE scan_id = ?",
                (row[0],),
            ).fetchall()
        except sqlite3.Error as error:
            raise CatalogError(f"Could not read the previous scan: {error}") from error
        observations = (_observation(r) for r in rows)
        return {o.path: o for o in observations}

    def observations(self, scan_id: ScanId) -> tuple[FileObservation, ...]:
        try:
            rows = self._db.execute(
                f"SELECT {_OBSERVATION_COLUMNS} FROM file_observations WHERE scan_id = ?"
                " ORDER BY path",
                (str(scan_id),),
            ).fetchall()
        except sqlite3.Error as error:
            raise CatalogError(f"Could not read the scan: {error}") from error
        return tuple(_observation(r) for r in rows)

    def scan_status(self, scan_id: ScanId) -> ScanStatus | None:
        row = self._db.execute("SELECT status FROM scans WHERE id = ?", (str(scan_id),)).fetchone()
        return None if row is None else ScanStatus(str(row[0]))

    def finish_scan(
        self,
        scan_id: ScanId,
        *,
        status: ScanStatus,
        observations: Sequence[FileObservation],
        new_versions: Sequence[NewVersion],
        at: datetime,
    ) -> None:
        if status is ScanStatus.RUNNING:
            raise InvalidOperationError("A scan cannot finish as running.")
        moment = to_micros(at)
        with guarded_transaction(self._db):
            row = self._db.execute(
                "SELECT volume_id, status FROM scans WHERE id = ?", (str(scan_id),)
            ).fetchone()
            if row is None or row[1] != ScanStatus.RUNNING.value:
                raise InvalidOperationError("This scan is not running any more.")
            volume_id = str(row[0])
            self._db.executemany(
                "INSERT INTO file_identities (id, created_at, origin_volume_id) VALUES (?, ?, ?)",
                [(str(v.file_id), moment, volume_id) for v in new_versions if v.new_file],
            )
            self._db.executemany(
                "INSERT INTO file_versions"
                " (id, file_id, size_bytes, modified_time_ns, sha256, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (
                        str(v.version_id),
                        str(v.file_id),
                        v.size_bytes,
                        v.modified_time_ns,
                        v.sha256,
                        moment,
                    )
                    for v in new_versions
                ],
            )
            self._db.executemany(
                f"INSERT INTO file_observations (scan_id, {_OBSERVATION_COLUMNS})"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        str(scan_id),
                        str(o.path),
                        o.verdict.value,
                        o.size_bytes,
                        o.modified_time_ns,
                        o.sha256,
                        None if o.hash_source is None else o.hash_source.value,
                        None if o.file_id is None else str(o.file_id),
                        None if o.version_id is None else str(o.version_id),
                        None if o.moved_from is None else str(o.moved_from),
                        o.note,
                    )
                    for o in observations
                ],
            )
            self._db.execute(
                "UPDATE scans SET status = ?, finished_at = ? WHERE id = ?",
                (status.value, moment, str(scan_id)),
            )

    def versions_of(self, file_id: FileId) -> tuple[str, ...]:
        """SHA-256 of every version of a file, oldest first (for reports and tests)."""
        rows = self._db.execute(
            "SELECT sha256 FROM file_versions WHERE file_id = ? ORDER BY created_at, rowid",
            (str(file_id),),
        ).fetchall()
        return tuple(str(r[0]) for r in rows)
