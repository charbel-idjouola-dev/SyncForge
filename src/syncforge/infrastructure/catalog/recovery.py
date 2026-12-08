"""Read, from the catalog, everything a drive must carry to be recovered alone (D08.5)."""

import re
import sqlite3
from collections import defaultdict
from pathlib import PurePosixPath

from syncforge.application.errors import CatalogError
from syncforge.domain.backups import BackupSet
from syncforge.domain.identifiers import VolumeId
from syncforge.domain.paths import RelativePath, make_relative_path
from syncforge.domain.recovery import CopyKind, RecoveryCopy, RecoveryFile, RecoverySet
from syncforge.engines.backup import TRASH_FOLDER, VERSIONS_FOLDER
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import from_micros

_STAMPED = re.compile(r"^(?P<stem>.+?)\.syncforge-[vd]\d{8}-\d{6}(?:-\d+)?(?P<suffix>\.[^.]*)?$")


def logical_path(in_set: RelativePath) -> RelativePath:
    """Original path of a copy inside a set: removes the versions / trash folder and stamp."""
    parts = PurePosixPath(in_set).parts
    if parts[0] not in (VERSIONS_FOLDER, TRASH_FOLDER) or len(parts) < 2:
        return in_set
    name = parts[-1]
    match = _STAMPED.match(name)
    if match is not None:
        name = match["stem"] + (match["suffix"] or "")
    return make_relative_path(str(PurePosixPath(*parts[1:-1], name)))


class SqliteRecoveryReader:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection

    def sets_on(self, volume_id: VolumeId) -> list[RecoverySet]:
        sets = [
            s
            for s in SqliteBackupCatalog(self._db).list_sets()
            if s.destination_volume_id == volume_id
        ]
        return [self.read_set(s) for s in sets]

    def read_set(self, backup_set: BackupSet) -> RecoverySet:
        root = str(backup_set.destination_root)
        try:
            rows = self._db.execute(
                "SELECT c.path, v.file_id, v.sha256, v.size_bytes, v.created_at, c.retired_at,"
                " bf.source_path"
                " FROM stored_copies c JOIN file_versions v ON v.id = c.version_id"
                " LEFT JOIN backup_files bf ON bf.file_id = v.file_id AND bf.set_id = ?"
                " WHERE c.volume_id = ? AND c.status = 'available'"
                " AND substr(c.path, 1, ?) = ?"
                " ORDER BY v.created_at, c.path",
                (
                    str(backup_set.id),
                    str(backup_set.destination_volume_id),
                    len(root) + 1,
                    root + "/",
                ),
            ).fetchall()
        except sqlite3.Error as error:
            raise CatalogError(f"Could not read the catalog: {error}") from error
        by_file: defaultdict[str, list[tuple[RecoveryCopy, str | None]]] = defaultdict(list)
        for path, file_id, sha, size, created, retired, source_path in rows:
            copy_path = str(path)
            tracked = None if source_path is None else str(source_path)
            if retired is not None:
                kind, at = CopyKind.TRASH, int(str(retired))
            elif tracked is not None and copy_path == f"{root}/{tracked}":
                kind, at = CopyKind.CURRENT, int(str(created))
            else:
                kind, at = CopyKind.VERSION, int(str(created))
            copy = RecoveryCopy(
                make_relative_path(copy_path), str(sha), int(str(size)), from_micros(at), kind
            )
            by_file[str(file_id)].append((copy, tracked))
        files: list[RecoveryFile] = []
        for entries in by_file.values():
            copies = sorted((c for c, _ in entries), key=lambda c: (c.at, str(c.copy_path)))
            tracked = next((t for _, t in entries if t is not None), None)
            if tracked is not None:
                path = make_relative_path(tracked)
            else:
                latest = copies[-1].copy_path
                path = logical_path(make_relative_path(str(latest)[len(root) + 1 :]))
            files.append(RecoveryFile(path, tracked is not None, tuple(copies)))
        files.sort(key=lambda f: str(f.path))
        return RecoverySet(
            backup_set.name,
            backup_set.policy,
            backup_set.source_root,
            backup_set.destination_root,
            tuple(files),
        )
