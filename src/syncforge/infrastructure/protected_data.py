"""Gather what the "Données protégées" page shows (milestone 09 m, D09-g). Reads only.

The files of the computer are listed (no file is read, only its size and time) and
set against what the catalog knows of their copies: the last version of each backup
or mirror, the last state of each two-way pair. Nothing is written, on the computer,
on a drive or in the catalog.
"""

import os
import sqlite3
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import syncforge
from syncforge.application.exclusions import is_excluded_by
from syncforge.application.protected import (
    CopyFact,
    CopyState,
    FileProtection,
    FolderProtection,
    ProtectionOfFolder,
    judge,
    ordered,
)
from syncforge.domain.backups import BackupSet, TrackedFile
from syncforge.domain.enums import SetPolicy
from syncforge.domain.errors import InvalidLogicalPathError
from syncforge.domain.identifiers import VolumeId
from syncforge.domain.paths import RelativePath, make_relative_path
from syncforge.domain.sync import SyncBase
from syncforge.engines.scanner import is_excluded
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import open_catalog
from syncforge.infrastructure.catalog.exclusions import SqliteExclusions
from syncforge.infrastructure.catalog.following import SqliteFollowing
from syncforge.infrastructure.catalog.sync import SqliteSyncCatalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry


@dataclass(frozen=True, slots=True)
class _Seen:
    size: int
    modified_ns: int | None


def _same(size: int, modified_ns: int | None, seen: _Seen) -> bool:
    """As the engines judge it: same size and same time means the same file."""
    return modified_ns is not None and (size, modified_ns) == (seen.size, seen.modified_ns)


def computer_files(root: Path) -> Iterator[tuple[RelativePath, _Seen]]:
    """Every file under ``root``; links and SyncForge's own folder are not followed."""
    for directory, folders, files in os.walk(root, onerror=None, followlinks=False):
        base = Path(directory)
        folders[:] = sorted(
            name
            for name in folders
            if not (base / name).is_symlink() and not _is_skipped(root, base / name)
        )
        for name in sorted(files):
            path = base / name
            if path.is_symlink():
                continue
            try:
                relative = make_relative_path(path.relative_to(root).as_posix())
            except InvalidLogicalPathError:
                continue  # a name no drive can hold (a backslash on macOS)
            if is_excluded(relative):
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            yield relative, _Seen(stat.st_size, stat.st_mtime_ns)


def _is_skipped(root: Path, folder: Path) -> bool:
    return is_excluded(make_relative_path(f"{folder.relative_to(root).as_posix()}/x"))


class ProtectedData:
    def __init__(
        self,
        catalog_path: Path,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        list_files: Callable[[Path], Iterator[tuple[RelativePath, _Seen]]] = computer_files,
    ) -> None:
        self._catalog_path = catalog_path
        self._clock = clock
        self._list_files = list_files

    @contextmanager
    def _db(self) -> Generator[sqlite3.Connection]:
        db = open_catalog(self._catalog_path, application_version=syncforge.__version__)
        try:
            yield db
        finally:
            db.close()

    def sources(self) -> tuple[str, ...]:
        """The followed folders of the computer, each once, in name order."""
        with self._db() as db:
            found = [s.source_root for s in SqliteBackupCatalog(db).list_sets()]
            found += [p.pc_root for p in SqliteSyncCatalog(db).list_pairs()]
        unique = {_key(source): source for source in found}
        return tuple(sorted(unique.values(), key=lambda s: Path(s).name.casefold()))

    def folders(self) -> tuple[FolderProtection, ...]:
        return tuple(self.folder(source) for source in self.sources())

    def folder(self, source: str) -> FolderProtection:
        """Every file of one followed folder, with its copies (UI-11, UI-12)."""
        with self._db() as db:
            labels = {r.volume_id: r.label for r in SqliteVolumeRegistry(db).all_records()}
            stopped = SqliteFollowing(db).stopped()
            backups = SqliteBackupCatalog(db)
            sets = [s for s in backups.list_sets() if _key(s.source_root) == _key(source)]
            sync = SqliteSyncCatalog(db)
            pairs = [p for p in sync.list_pairs() if _key(p.pc_root) == _key(source)]
            tracked = {s.id: backups.tracked_files(s.id) for s in sets}
            rules = {s.id: SqliteExclusions(db).rules(s.id) for s in sets}
            bases = {p.id: sync.base(p.id) for p in pairs}
            synced = {p.id: sync.synced_at(p.id) for p in pairs}
        protections = tuple(
            [
                ProtectionOfFolder(
                    s.name, s.policy, labels.get(s.destination_volume_id, "?"), s.id in stopped
                )
                for s in sets
            ]
            + [
                ProtectionOfFolder(
                    p.name, SetPolicy.TWO_WAY, labels.get(p.volume_id, "?"), p.id in stopped
                )
                for p in pairs
            ]
        )
        root = Path(source)
        if not root.is_dir():
            return FolderProtection(source, protections, (), 0, missing=True)
        files: list[FileProtection] = []
        excluded = 0
        for path, seen in self._list_files(root):
            copying = [s for s in sets if not is_excluded_by(rules[s.id], path)]
            if not copying and not pairs:
                excluded += 1
                continue
            copies = [
                _backup_copy(s, labels, known, seen)
                for s in copying
                if (known := tracked[s.id].get(path)) is not None
            ]
            copies += [
                _sync_copy(p.name, p.volume_id, labels, p.key_root, base, seen, synced[p.id])
                for p in pairs
                if (base := bases[p.id].get(path)) is not None
            ]
            files.append(
                FileProtection(
                    str(path),
                    seen.size,
                    None
                    if seen.modified_ns is None
                    else datetime.fromtimestamp(seen.modified_ns / 1e9, UTC),
                    judge(copies),
                    tuple(copies),
                )
            )
        return FolderProtection(source, protections, ordered(files), excluded)


def _key(source: str) -> str:
    return os.path.normcase(os.path.normpath(source))


def _backup_copy(
    backup_set: BackupSet, labels: dict[VolumeId, str], known: TrackedFile, seen: _Seen
) -> CopyFact:
    if known.copy_path is None:
        state = CopyState.DAMAGED
    elif _same(known.source_size_bytes, known.source_modified_time_ns, seen):
        state = CopyState.CURRENT
    else:
        state = CopyState.OLDER
    return CopyFact(
        protection=backup_set.name,
        policy=backup_set.policy,
        volume_id=backup_set.destination_volume_id,
        drive_label=labels.get(backup_set.destination_volume_id, "?"),
        state=state,
        copied_at=known.version_created_at,
        path_on_drive=None if known.copy_path is None else str(known.copy_path),
    )


def _sync_copy(
    name: str,
    volume_id: VolumeId,
    labels: dict[VolumeId, str],
    key_root: RelativePath,
    base: SyncBase,
    seen: _Seen,
    synced: dict[RelativePath, datetime],
) -> CopyFact:
    if base.key_suspect:
        state = CopyState.DAMAGED
    elif _same(base.pc_size_bytes, base.pc_modified_time_ns, seen):
        state = CopyState.CURRENT
    else:
        state = CopyState.OLDER
    return CopyFact(
        protection=name,
        policy=SetPolicy.TWO_WAY,
        volume_id=volume_id,
        drive_label=labels.get(volume_id, "?"),
        state=state,
        copied_at=synced.get(base.path),
        path_on_drive=str(key_root / base.path),
    )
