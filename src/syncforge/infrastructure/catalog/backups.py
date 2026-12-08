"""SQLite implementation of ``BackupCatalog``, plus backup set management."""

import sqlite3
import uuid
from datetime import datetime
from uuid import UUID

from syncforge.application.errors import (
    CatalogError,
    EntryAlreadyExistsError,
    InvalidOperationError,
)
from syncforge.domain.backups import (
    BackedUpFile,
    BackupItem,
    BackupSet,
    MovedFile,
    TrackedFile,
)
from syncforge.domain.enums import BackupItemStatus, OperationStatus, SetPolicy
from syncforge.domain.identifiers import (
    BackupSetId,
    FileId,
    FileVersionId,
    OperationId,
    VolumeId,
    new_backup_set_id,
    new_operation_id,
)
from syncforge.domain.paths import RelativePath, make_relative_path
from syncforge.infrastructure.catalog.database import from_micros, to_micros
from syncforge.infrastructure.catalog.volumes import guarded_transaction

_SET_COLUMNS = "id, name, source_root, destination_volume_id, destination_root, created_at, policy"


def _set(row: tuple[object, ...]) -> BackupSet:
    set_id, name, source, volume, root, created, policy = row
    return BackupSet(
        id=BackupSetId(UUID(str(set_id))),
        name=str(name),
        source_root=str(source),
        destination_volume_id=VolumeId(UUID(str(volume))),
        destination_root=make_relative_path(str(root)),
        created_at=from_micros(int(str(created))),
        policy=SetPolicy(str(policy)),
    )


class SqliteBackupCatalog:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection

    # ----- Backup sets ------------------------------------------------------------

    def create_set(
        self,
        name: str,
        *,
        source_root: str,
        destination_volume_id: VolumeId,
        destination_root: RelativePath,
        at: datetime,
        policy: SetPolicy = SetPolicy.VERSIONED,
    ) -> BackupSet:
        backup_set = BackupSet(
            new_backup_set_id(),
            name,
            source_root,
            destination_volume_id,
            destination_root,
            at,
            policy,
        )
        with guarded_transaction(self._db):
            if self.find_set(name) is not None:
                raise EntryAlreadyExistsError(f"A backup set named {name!r} already exists.")
            self._db.execute(
                f"INSERT INTO backup_sets ({_SET_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    str(backup_set.id),
                    name,
                    source_root,
                    str(destination_volume_id),
                    str(destination_root),
                    to_micros(at),
                    str(policy),
                ),
            )
        return backup_set

    def find_set(self, name: str) -> BackupSet | None:
        row = self._one(f"SELECT {_SET_COLUMNS} FROM backup_sets WHERE name = ?", (name,))
        return None if row is None else _set(row)

    def list_sets(self) -> tuple[BackupSet, ...]:
        rows = self._all(f"SELECT {_SET_COLUMNS} FROM backup_sets ORDER BY name", ())
        return tuple(_set(row) for row in rows)

    # ----- BackupCatalog ----------------------------------------------------------

    def tracked_files(self, set_id: BackupSetId) -> dict[RelativePath, TrackedFile]:
        rows = self._all(
            "SELECT bf.source_path, bf.file_id, bf.source_size_bytes, bf.source_modified_time_ns,"
            " v.id, v.sha256, v.created_at,"
            " (SELECT c.path FROM stored_copies c WHERE c.version_id = v.id"
            "  AND c.volume_id = s.destination_volume_id AND c.status = 'available'"
            "  ORDER BY c.path LIMIT 1)"
            " FROM backup_files bf"
            " JOIN backup_sets s ON s.id = bf.set_id"
            " JOIN file_versions v ON v.id = (SELECT id FROM file_versions"
            "  WHERE file_id = bf.file_id ORDER BY created_at DESC, rowid DESC LIMIT 1)"
            " WHERE bf.set_id = ?",
            (str(set_id),),
        )
        tracked: dict[RelativePath, TrackedFile] = {}
        for path, file_id, size, mtime, version, sha, created, copy in rows:
            source_path = make_relative_path(str(path))
            tracked[source_path] = TrackedFile(
                source_path=source_path,
                file_id=FileId(UUID(str(file_id))),
                source_size_bytes=int(str(size)),
                source_modified_time_ns=None if mtime is None else int(str(mtime)),
                version_id=FileVersionId(UUID(str(version))),
                sha256=str(sha),
                version_created_at=from_micros(int(str(created))),
                copy_path=None if copy is None else make_relative_path(str(copy)),
            )
        return tracked

    def begin_operation(self, backup_set: BackupSet, *, at: datetime) -> OperationId:
        operation_id = new_operation_id()
        moment = to_micros(at)
        with guarded_transaction(self._db):
            self._db.execute(
                "UPDATE operations SET status = 'failed', finished_at = ?,"
                " note = 'Interrupted: SyncForge stopped during this backup.'"
                " WHERE set_id = ? AND status = 'running'",
                (moment, str(backup_set.id)),
            )
            self._db.execute(
                "INSERT INTO operations (id, kind, set_id, started_at, status)"
                " VALUES (?, 'backup', ?, ?, 'running')",
                (str(operation_id), str(backup_set.id), moment),
            )
        return operation_id

    def record_backed_up(
        self, operation_id: OperationId, item: BackedUpFile, *, at: datetime
    ) -> None:
        moment = to_micros(at)
        with guarded_transaction(self._db):
            set_id, volume_id = self._running(operation_id)
            if item.new_file:
                self._db.execute(
                    "INSERT INTO file_identities (id, created_at) VALUES (?, ?)",
                    (str(item.file_id), moment),
                )
            if item.new_version:
                self._db.execute(
                    "INSERT INTO file_versions"
                    " (id, file_id, size_bytes, modified_time_ns, sha256, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        str(item.version_id),
                        str(item.file_id),
                        item.size_bytes,
                        item.source_modified_time_ns,
                        item.sha256,
                        moment,
                    ),
                )
            if item.superseded_copy is not None:
                old, new = item.superseded_copy
                # A copy found damaged or missing (D04.2) was never trusted again: once set
                # aside it is forgotten, and the file stays on the drive, untouched.
                self._db.execute(
                    "DELETE FROM stored_copies"
                    " WHERE volume_id = ? AND path = ? AND status <> 'available'",
                    (volume_id, str(old)),
                )
                self._db.execute(
                    "UPDATE stored_copies SET path = ? WHERE volume_id = ? AND path = ?",
                    (str(new), volume_id, str(old)),
                )
            existing = self._db.execute(
                "SELECT id FROM stored_copies WHERE volume_id = ? AND path = ?",
                (volume_id, str(item.copy_path)),
            ).fetchone()
            if existing is None:
                self._db.execute(
                    "INSERT INTO stored_copies"
                    " (id, version_id, volume_id, path, status, last_verified_at)"
                    " VALUES (?, ?, ?, ?, 'available', ?)",
                    (
                        str(uuid.uuid4()),
                        str(item.version_id),
                        volume_id,
                        str(item.copy_path),
                        moment,
                    ),
                )
            else:
                self._db.execute(
                    "UPDATE stored_copies SET version_id = ?, status = 'available',"
                    " last_verified_at = ? WHERE id = ?",
                    (str(item.version_id), moment, existing[0]),
                )
            self._db.execute(
                "INSERT INTO backup_files"
                " (set_id, source_path, file_id, source_size_bytes, source_modified_time_ns)"
                " VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT (set_id, source_path) DO UPDATE SET file_id = excluded.file_id,"
                " source_size_bytes = excluded.source_size_bytes,"
                " source_modified_time_ns = excluded.source_modified_time_ns",
                (
                    set_id,
                    str(item.source_path),
                    str(item.file_id),
                    item.size_bytes,
                    item.source_modified_time_ns,
                ),
            )
            status = BackupItemStatus.COPIED if item.bytes_copied else BackupItemStatus.UNCHANGED
            reason = None if item.bytes_copied else "Already on the destination."
            self._insert_item(
                operation_id, BackupItem(item.source_path, status, item.bytes_copied, reason)
            )

    def record_move(self, operation_id: OperationId, move: MovedFile) -> None:
        """A file moved or renamed on the source, reproduced by a rename on the destination."""
        with guarded_transaction(self._db):
            set_id, volume_id = self._running(operation_id)
            cursor = self._db.execute(
                "UPDATE backup_files SET source_path = ?, source_size_bytes = ?,"
                " source_modified_time_ns = ? WHERE set_id = ? AND source_path = ? AND file_id = ?",
                (
                    str(move.new_path),
                    move.size_bytes,
                    move.modified_time_ns,
                    set_id,
                    str(move.old_path),
                    str(move.file_id),
                ),
            )
            if cursor.rowcount != 1:
                raise InvalidOperationError(f"{move.old_path} is not tracked by this set.")
            self._db.execute(
                "UPDATE stored_copies SET path = ? WHERE volume_id = ? AND path = ?",
                (str(move.new_copy), volume_id, str(move.old_copy)),
            )
            self._insert_item(
                operation_id,
                BackupItem(move.new_path, BackupItemStatus.MOVED, reason=f"from {move.old_path}"),
            )

    def record_trashed(
        self,
        operation_id: OperationId,
        path: RelativePath,
        *,
        copy: RelativePath,
        trash_copy: RelativePath,
        at: datetime,
    ) -> None:
        """A deletion confirmed by a person: the copy now lies in the trash, untracked."""
        with guarded_transaction(self._db):
            set_id, volume_id = self._running(operation_id)
            cursor = self._db.execute(
                "DELETE FROM backup_files WHERE set_id = ? AND source_path = ?",
                (set_id, str(path)),
            )
            if cursor.rowcount != 1:
                raise InvalidOperationError(f"{path} is not tracked by this set.")
            self._db.execute(
                "UPDATE stored_copies SET path = ?, retired_at = ?"
                " WHERE volume_id = ? AND path = ?",
                (str(trash_copy), to_micros(at), volume_id, str(copy)),
            )
            self._insert_item(
                operation_id,
                BackupItem(path, BackupItemStatus.TRASHED, reason=f"moved to {trash_copy}"),
            )

    def record_item(self, operation_id: OperationId, item: BackupItem) -> None:
        with guarded_transaction(self._db):
            self._running(operation_id)
            self._insert_item(operation_id, item)

    def finish_operation(
        self, operation_id: OperationId, status: OperationStatus, *, at: datetime, note: str | None
    ) -> None:
        if status is OperationStatus.RUNNING:
            raise InvalidOperationError("An operation cannot finish as running.")
        with guarded_transaction(self._db):
            self._running(operation_id)
            self._db.execute(
                "UPDATE operations SET status = ?, finished_at = ?, note = ? WHERE id = ?",
                (status.value, to_micros(at), note, str(operation_id)),
            )

    # ----- Reading results --------------------------------------------------------

    def operation_status(self, operation_id: OperationId) -> OperationStatus | None:
        row = self._one("SELECT status FROM operations WHERE id = ?", (str(operation_id),))
        return None if row is None else OperationStatus(str(row[0]))

    def operation_items(self, operation_id: OperationId) -> tuple[BackupItem, ...]:
        rows = self._all(
            "SELECT path, status, bytes_copied, reason FROM operation_items"
            " WHERE operation_id = ? ORDER BY path, id",
            (str(operation_id),),
        )
        return tuple(
            BackupItem(
                make_relative_path(str(path)),
                BackupItemStatus(str(status)),
                int(str(copied)),
                None if reason is None else str(reason),
            )
            for path, status, copied, reason in rows
        )

    def copies_of(self, file_id: FileId) -> tuple[tuple[str, str], ...]:
        """(path, SHA-256) of every available copy of a file, oldest version first."""
        rows = self._all(
            "SELECT c.path, v.sha256 FROM stored_copies c"
            " JOIN file_versions v ON v.id = c.version_id"
            " WHERE v.file_id = ? AND c.status = 'available'"
            " ORDER BY v.created_at, v.rowid",
            (str(file_id),),
        )
        return tuple((str(path), str(sha)) for path, sha in rows)

    # ----- Internals --------------------------------------------------------------

    def _running(self, operation_id: OperationId) -> tuple[str, str]:
        row = self._db.execute(
            "SELECT o.status, o.set_id, s.destination_volume_id FROM operations o"
            " JOIN backup_sets s ON s.id = o.set_id WHERE o.id = ?",
            (str(operation_id),),
        ).fetchone()
        if row is None or row[0] != OperationStatus.RUNNING.value:
            raise InvalidOperationError("This backup is not running any more.")
        return str(row[1]), str(row[2])

    def _insert_item(self, operation_id: OperationId, item: BackupItem) -> None:
        self._db.execute(
            "INSERT INTO operation_items (operation_id, path, status, bytes_copied, reason)"
            " VALUES (?, ?, ?, ?, ?)",
            (str(operation_id), str(item.path), item.status.value, item.bytes_copied, item.reason),
        )

    def _one(self, sql: str, parameters: tuple[object, ...]) -> tuple[object, ...] | None:
        try:
            return self._db.execute(sql, parameters).fetchone()
        except sqlite3.Error as error:
            raise CatalogError(f"Could not read the catalog: {error}") from error

    def _all(self, sql: str, parameters: tuple[object, ...]) -> list[tuple[object, ...]]:
        try:
            return self._db.execute(sql, parameters).fetchall()
        except sqlite3.Error as error:
            raise CatalogError(f"Could not read the catalog: {error}") from error
