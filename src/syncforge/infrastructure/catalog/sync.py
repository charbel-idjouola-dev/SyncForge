"""SQLite storage of two-way synchronisation pairs, bases and conflicts."""

import sqlite3
from collections.abc import Sequence
from datetime import datetime
from pathlib import PurePosixPath
from uuid import UUID, uuid4, uuid5

from syncforge.application.errors import CatalogError, InvalidOperationError
from syncforge.application.ports.sync import KeptCopy, SyncPair, SyncRunItem
from syncforge.domain.enums import ConflictChoice, SetPolicy
from syncforge.domain.identifiers import (
    FileId,
    FileVersionId,
    StoredCopyId,
    SyncPairId,
    VolumeId,
    new_sync_pair_id,
)
from syncforge.domain.paths import RelativePath, make_relative_path
from syncforge.domain.recovery import CopyKind, RecoveryCopy, RecoveryFile, RecoverySet
from syncforge.domain.retention import StoredVersion
from syncforge.domain.sync import SyncBase, SyncConflict
from syncforge.infrastructure.catalog.database import from_micros, to_micros
from syncforge.infrastructure.catalog.volumes import guarded_transaction

_PAIR = "SELECT id, name, pc_root, volume_id, key_root FROM sync_pairs"


def _pair(row: tuple[object, ...]) -> SyncPair:
    pair_id, name, pc_root, volume_id, key_root = row
    return SyncPair(
        SyncPairId(UUID(str(pair_id))),
        str(name),
        str(pc_root),
        VolumeId(UUID(str(volume_id))),
        make_relative_path(str(key_root)),
    )


def _int(value: object) -> int | None:
    return None if value is None else int(str(value))


class SqliteSyncCatalog:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection

    # ----- Pairs ------------------------------------------------------------------

    def create_pair(
        self,
        name: str,
        *,
        pc_root: str,
        volume_id: VolumeId,
        key_root: RelativePath,
        at: datetime,
    ) -> SyncPair:
        pair = SyncPair(new_sync_pair_id(), name, pc_root, volume_id, key_root)
        try:
            with guarded_transaction(self._db):
                self._db.execute(
                    "INSERT INTO sync_pairs (id, name, pc_root, volume_id, key_root, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (str(pair.id), name, pc_root, str(volume_id), str(key_root), to_micros(at)),
                )
        except CatalogError as error:
            raise InvalidOperationError(f"The name {name!r} is already used.") from error
        return pair

    def find_pair(self, name: str) -> SyncPair | None:
        row = self._db.execute(f"{_PAIR} WHERE name = ?", (name,)).fetchone()
        return None if row is None else _pair(row)

    def list_pairs(self) -> list[SyncPair]:
        return [_pair(row) for row in self._db.execute(f"{_PAIR} ORDER BY name").fetchall()]

    # ----- Bases ------------------------------------------------------------------

    def base(self, pair_id: SyncPairId) -> dict[RelativePath, SyncBase]:
        try:
            rows = self._db.execute(
                "SELECT path, sha256, pc_size_bytes, pc_modified_time_ns, key_size_bytes,"
                " key_modified_time_ns, key_suspect FROM sync_base WHERE pair_id = ?",
                (str(pair_id),),
            ).fetchall()
        except sqlite3.Error as error:
            raise CatalogError(f"Could not read the catalog: {error}") from error
        result: dict[RelativePath, SyncBase] = {}
        for path, sha, pc_size, pc_time, key_size, key_time, suspect in rows:
            entry = SyncBase(
                make_relative_path(str(path)),
                str(sha),
                int(str(pc_size)),
                _int(pc_time),
                int(str(key_size)),
                _int(key_time),
                bool(suspect),
            )
            result[entry.path] = entry
        return result

    def set_base(self, pair_id: SyncPairId, entry: SyncBase, *, at: datetime) -> None:
        with guarded_transaction(self._db):
            self._db.execute(
                "INSERT INTO sync_base (pair_id, path, sha256, pc_size_bytes,"
                " pc_modified_time_ns, key_size_bytes, key_modified_time_ns, synced_at,"
                " key_suspect) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (pair_id, path) DO UPDATE SET key_suspect = excluded.key_suspect,"
                " sha256 = excluded.sha256, pc_size_bytes = excluded.pc_size_bytes,"
                " pc_modified_time_ns = excluded.pc_modified_time_ns,"
                " key_size_bytes = excluded.key_size_bytes,"
                " key_modified_time_ns = excluded.key_modified_time_ns,"
                " synced_at = excluded.synced_at",
                (
                    str(pair_id),
                    str(entry.path),
                    entry.sha256,
                    entry.pc_size_bytes,
                    entry.pc_modified_time_ns,
                    entry.key_size_bytes,
                    entry.key_modified_time_ns,
                    to_micros(at),
                    int(entry.key_suspect),
                ),
            )

    def remove_base(self, pair_id: SyncPairId, path: RelativePath) -> None:
        with guarded_transaction(self._db):
            self._db.execute(
                "DELETE FROM sync_base WHERE pair_id = ? AND path = ?", (str(pair_id), str(path))
            )

    # ----- Conflicts ----------------------------------------------------------------

    def open_conflicts(self, pair_id: SyncPairId) -> dict[RelativePath, SyncConflict]:
        rows = self._db.execute(
            "SELECT path, pc_sha256, key_sha256 FROM sync_conflicts"
            " WHERE pair_id = ? AND resolution IS NULL ORDER BY path",
            (str(pair_id),),
        ).fetchall()
        result: dict[RelativePath, SyncConflict] = {}
        for path, pc_sha, key_sha in rows:
            conflict = SyncConflict(make_relative_path(str(path)), str(pc_sha), str(key_sha))
            result[conflict.path] = conflict
        return result

    def open_conflict(self, pair_id: SyncPairId, conflict: SyncConflict, *, at: datetime) -> None:
        with guarded_transaction(self._db):
            updated = self._db.execute(
                "UPDATE sync_conflicts SET pc_sha256 = ?, key_sha256 = ?"
                " WHERE pair_id = ? AND path = ? AND resolution IS NULL",
                (conflict.pc_sha256, conflict.key_sha256, str(pair_id), str(conflict.path)),
            )
            if updated.rowcount == 0:
                self._db.execute(
                    "INSERT INTO sync_conflicts (pair_id, path, pc_sha256, key_sha256, detected_at)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (
                        str(pair_id),
                        str(conflict.path),
                        conflict.pc_sha256,
                        conflict.key_sha256,
                        to_micros(at),
                    ),
                )

    def close_conflict(
        self,
        pair_id: SyncPairId,
        path: RelativePath,
        resolution: ConflictChoice | None,
        *,
        at: datetime,
    ) -> None:
        with guarded_transaction(self._db):
            self._db.execute(
                "UPDATE sync_conflicts SET resolution = ?, resolved_at = ?"
                " WHERE pair_id = ? AND path = ? AND resolution IS NULL",
                (
                    "superseded" if resolution is None else str(resolution),
                    to_micros(at),
                    str(pair_id),
                    str(path),
                ),
            )

    def mark_key_suspect(self, pair_id: SyncPairId, path: RelativePath) -> None:
        """A drive check found the drive copy damaged (D04.2)."""
        with guarded_transaction(self._db):
            self._db.execute(
                "UPDATE sync_base SET key_suspect = 1 WHERE pair_id = ? AND path = ?",
                (str(pair_id), str(path)),
            )

    # ----- Copies kept on the drive (SyncForge Versions, SyncForge Trash) ----------

    def record_kept(self, pair_id: SyncPairId, copy: KeptCopy) -> None:
        with guarded_transaction(self._db):
            self._db.execute(
                "INSERT INTO sync_kept"
                " (id, pair_id, path, copy_path, sha256, size_bytes, kind, kept_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(copy.id),
                    str(pair_id),
                    str(copy.path),
                    str(copy.copy_path),
                    copy.sha256,
                    copy.size_bytes,
                    copy.kind,
                    to_micros(copy.kept_at),
                ),
            )

    def kept(self, pair_id: SyncPairId) -> list[KeptCopy]:
        rows = self._db.execute(
            "SELECT id, path, copy_path, sha256, size_bytes, kind, kept_at FROM sync_kept"
            " WHERE pair_id = ? AND deleted_at IS NULL ORDER BY kept_at, copy_path",
            (str(pair_id),),
        ).fetchall()
        return [
            KeptCopy(
                UUID(str(kept_id)),
                make_relative_path(str(path)),
                make_relative_path(str(copy_path)),
                str(sha),
                int(str(size)),
                str(kind),
                from_micros(int(str(kept_at))),
            )
            for kept_id, path, copy_path, sha, size, kind, kept_at in rows
        ]

    # ----- Journal of the runs (history) -------------------------------------------

    def begin_run(self, pair_id: SyncPairId, *, at: datetime) -> UUID:
        run_id = uuid4()
        moment = to_micros(at)
        with guarded_transaction(self._db):
            self._db.execute(
                "UPDATE sync_runs SET status = 'failed', finished_at = ?,"
                " note = 'Interrupted: SyncForge stopped during this synchronisation.'"
                " WHERE pair_id = ? AND status = 'running'",
                (moment, str(pair_id)),
            )
            self._db.execute(
                "INSERT INTO sync_runs (id, pair_id, started_at, status)"
                " VALUES (?, ?, ?, 'running')",
                (str(run_id), str(pair_id), moment),
            )
        return run_id

    def finish_run(
        self,
        run_id: UUID,
        *,
        status: str,
        items: Sequence[SyncRunItem],
        bytes_copied: int,
        note: str | None,
        at: datetime,
    ) -> None:
        if status == "running":
            raise InvalidOperationError("A finished synchronisation needs a final status.")
        with guarded_transaction(self._db):
            updated = self._db.execute(
                "UPDATE sync_runs SET status = ?, finished_at = ?, bytes_copied = ?, note = ?"
                " WHERE id = ? AND status = 'running'",
                (status, to_micros(at), bytes_copied, note, str(run_id)),
            )
            if updated.rowcount != 1:
                raise InvalidOperationError("This synchronisation is not running any more.")
            self._db.executemany(
                "INSERT INTO sync_run_items (run_id, path, action, done, note)"
                " VALUES (?, ?, ?, ?, ?)",
                [(str(run_id), str(i.path), str(i.action), int(i.done), i.note) for i in items],
            )

    def mark_kept_deleted(self, kept_id: UUID, *, at: datetime) -> None:
        with guarded_transaction(self._db):
            self._db.execute(
                "UPDATE sync_kept SET deleted_at = ? WHERE id = ? AND deleted_at IS NULL",
                (to_micros(at), str(kept_id)),
            )

    def synced_at(self, pair_id: SyncPairId) -> dict[RelativePath, datetime]:
        rows = self._db.execute(
            "SELECT path, synced_at FROM sync_base WHERE pair_id = ?", (str(pair_id),)
        ).fetchall()
        return {make_relative_path(str(p)): from_micros(int(str(t))) for p, t in rows}

    # ----- Views for the clean-up and the recovery files ---------------------------

    def retention_copies(self, volume_id: VolumeId) -> list[StoredVersion]:
        """Kept copies of every pair on the volume (deletable) and the current files
        (never deletable), as the retention rules see them (D03-a)."""
        result: list[StoredVersion] = []
        for pair in self.list_pairs():
            if pair.volume_id != volume_id:
                continue
            synced = self.synced_at(pair.id)
            for path, entry in self.base(pair.id).items():
                result.append(
                    StoredVersion(
                        StoredCopyId(uuid5(pair.id, f"current:{path}")),
                        FileId(uuid5(pair.id, str(path))),
                        FileVersionId(uuid5(pair.id, entry.sha256)),
                        _join(pair.key_root, path),
                        entry.key_size_bytes,
                        entry.sha256,
                        synced[path],
                        current=True,
                        protected=False,
                    )
                )
            for kept in self.kept(pair.id):
                result.append(
                    StoredVersion(
                        StoredCopyId(kept.id),
                        FileId(uuid5(pair.id, str(kept.path))),
                        FileVersionId(uuid5(pair.id, kept.sha256)),
                        kept.copy_path,
                        kept.size_bytes,
                        kept.sha256,
                        kept.kept_at,
                        current=False,
                        protected=False,
                    )
                )
        return result

    def recovery_sets(self, volume_id: VolumeId) -> list[RecoverySet]:
        sets: list[RecoverySet] = []
        for pair in self.list_pairs():
            if pair.volume_id != volume_id:
                continue
            base = self.base(pair.id)
            synced = self.synced_at(pair.id)
            copies: dict[RelativePath, list[RecoveryCopy]] = {}
            for kept in self.kept(pair.id):
                kind = CopyKind.TRASH if kept.kind == "trash" else CopyKind.VERSION
                copies.setdefault(kept.path, []).append(
                    RecoveryCopy(kept.copy_path, kept.sha256, kept.size_bytes, kept.kept_at, kind)
                )
            for path, entry in base.items():
                if entry.key_suspect:
                    continue
                copies.setdefault(path, []).append(
                    RecoveryCopy(
                        _join(pair.key_root, path),
                        entry.sha256,
                        entry.key_size_bytes,
                        synced[path],
                        CopyKind.CURRENT,
                        entry.key_modified_time_ns,
                    )
                )
            files = tuple(
                RecoveryFile(path, path in base, tuple(found))
                for path, found in sorted(copies.items(), key=lambda item: str(item[0]))
            )
            sets.append(
                RecoverySet(pair.name, SetPolicy.TWO_WAY, pair.pc_root, pair.key_root, files)
            )
        return sets


def _join(root: RelativePath, path: RelativePath) -> RelativePath:
    return make_relative_path(str(PurePosixPath(root, path)))
