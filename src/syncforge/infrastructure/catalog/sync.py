"""SQLite storage of two-way synchronisation pairs, bases and conflicts."""

import sqlite3
from datetime import datetime
from uuid import UUID

from syncforge.application.errors import CatalogError, InvalidOperationError
from syncforge.application.ports.sync import SyncPair
from syncforge.domain.enums import ConflictChoice
from syncforge.domain.identifiers import SyncPairId, VolumeId, new_sync_pair_id
from syncforge.domain.paths import RelativePath, make_relative_path
from syncforge.domain.sync import SyncBase, SyncConflict
from syncforge.infrastructure.catalog.database import to_micros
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
                " key_modified_time_ns FROM sync_base WHERE pair_id = ?",
                (str(pair_id),),
            ).fetchall()
        except sqlite3.Error as error:
            raise CatalogError(f"Could not read the catalog: {error}") from error
        result: dict[RelativePath, SyncBase] = {}
        for path, sha, pc_size, pc_time, key_size, key_time in rows:
            entry = SyncBase(
                make_relative_path(str(path)),
                str(sha),
                int(str(pc_size)),
                _int(pc_time),
                int(str(key_size)),
                _int(key_time),
            )
            result[entry.path] = entry
        return result

    def set_base(self, pair_id: SyncPairId, entry: SyncBase, *, at: datetime) -> None:
        with guarded_transaction(self._db):
            self._db.execute(
                "INSERT INTO sync_base (pair_id, path, sha256, pc_size_bytes,"
                " pc_modified_time_ns, key_size_bytes, key_modified_time_ns, synced_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (pair_id, path) DO UPDATE SET"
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
