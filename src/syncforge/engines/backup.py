"""Backup engine: versioned backup of a source folder to a destination (D06, D08-b).

Contract (see docs/milestones/04-backup.md):

* a copy is valid only once read back with the SHA-256 computed from the source;
* a previous copy is moved to the versions folder, never destroyed;
* a file missing from the source keeps its copies;
* a source changing during the copy produces no version;
* one failing file does not stop the others; a full destination stops the run;
* writes happen only on a volume identified with high confidence.
"""

import hashlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PurePosixPath

from syncforge.application.errors import (
    EntryNotFoundError,
    InsufficientSpaceError,
    InvalidOperationError,
    SyncForgeError,
)
from syncforge.application.ports.backups import BackupCatalog
from syncforge.application.ports.filesystem import FileSystem, VolumeAdapter
from syncforge.application.tasks.protocols import CancellationToken
from syncforge.application.volumes.manifest_codec import MANIFEST_DIRECTORY
from syncforge.domain.backups import BackedUpFile, BackupItem, BackupSet, TrackedFile
from syncforge.domain.entities import FileEntry
from syncforge.domain.enums import BackupItemStatus, FileKind, OperationStatus
from syncforge.domain.identifiers import OperationId, new_file_id, new_file_version_id
from syncforge.domain.paths import ROOT, RelativePath, make_relative_path, parent_of
from syncforge.domain.volumes import Identification

BLOCK_SIZE = 1024 * 1024
PART_SUFFIX = ".syncforge-part"
VERSIONS_FOLDER = "SyncForge Versions"
FAT32_MAX_FILE_BYTES = 4 * 1024**3 - 1
FREE_SPACE_RESERVE_BYTES = 64 * 1024**2
S = BackupItemStatus


def version_path(path: RelativePath, at: datetime, attempt: int = 1) -> RelativePath:
    """Name of an older version: ``name.syncforge-vYYYYMMDD-HHMMSS[-n].ext`` (UTC)."""
    stamp = at.astimezone(UTC).strftime("%Y%m%d-%H%M%S")
    if attempt > 1:
        stamp += f"-{attempt}"
    pure = PurePosixPath(path)
    suffix = pure.suffix if pure.stem else ""
    stem = pure.stem if pure.stem else pure.name
    name = f"{stem}.syncforge-v{stamp}{suffix}"
    return make_relative_path(str(PurePosixPath(VERSIONS_FOLDER, pure.parent, name)))


def _join(root: RelativePath, path: RelativePath) -> RelativePath:
    if root == ROOT:
        return path
    return make_relative_path(f"{root}/{path}")


class _NeverCancelled:
    @property
    def is_cancellation_requested(self) -> bool:
        return False


@dataclass(slots=True)
class BackupReport:
    operation_id: OperationId
    status: OperationStatus = OperationStatus.RUNNING
    items: list[BackupItem] = field(default_factory=list[BackupItem])
    leftovers_removed: int = 0
    note: str | None = None

    def count(self, status: BackupItemStatus) -> int:
        return sum(1 for item in self.items if item.status is status)

    @property
    def bytes_copied(self) -> int:
        return sum(item.bytes_copied for item in self.items)


class _Unstable(Exception):
    pass


class _VerificationFailed(Exception):
    pass


class BackupEngine:
    """Runs one backup at a time (it keeps the current operation while running)."""

    _operation_id: OperationId
    _root: RelativePath

    def __init__(
        self,
        catalog: BackupCatalog,
        *,
        clock: Callable[[], datetime],
        cancellation: CancellationToken | None = None,
        file_system_name: str | None = None,
        free_space_reserve: int = FREE_SPACE_RESERVE_BYTES,
    ) -> None:
        self._catalog = catalog
        self._clock = clock
        self._cancellation = cancellation or _NeverCancelled()
        self._file_system = (file_system_name or "").casefold()
        self._reserve = free_space_reserve

    def run(
        self,
        backup_set: BackupSet,
        source: FileSystem,
        destination: VolumeAdapter,
        identification: Identification,
    ) -> BackupReport:
        if not identification.writes_allowed or (
            identification.volume_id != backup_set.destination_volume_id
        ):
            raise InvalidOperationError(
                "The destination is not the recognised volume of this backup: nothing was written."
            )
        operation_id = self._catalog.begin_operation(backup_set, at=self._clock())
        self._operation_id = operation_id
        self._root = backup_set.destination_root
        report = BackupReport(operation_id)
        try:
            self._run(backup_set, source, destination, report)
        except SyncForgeError as error:
            report.status = OperationStatus.FAILED
            report.note = f"Stopped: {error.message}"
        self._catalog.finish_operation(
            operation_id, report.status, at=self._clock(), note=report.note
        )
        return report

    # ----- The run ----------------------------------------------------------------

    def _run(
        self,
        backup_set: BackupSet,
        source: FileSystem,
        destination: VolumeAdapter,
        report: BackupReport,
    ) -> None:
        root = backup_set.destination_root
        self._ensure_directory(destination, root)
        report.leftovers_removed = self._remove_leftovers(destination, root)
        tracked = self._catalog.tracked_files(backup_set.id)
        seen: set[RelativePath] = set()
        for entry in self._walk(source, ROOT, report):
            if self._cancellation.is_cancellation_requested:
                report.status = OperationStatus.CANCELLED
                report.note = "Cancelled between two files; no partial file was left."
                return
            seen.add(entry.path)
            item = self._backup_one(entry, tracked.get(entry.path), source, destination, root)
            report.items.append(item)
        for path in sorted(set(tracked) - seen, key=str):
            kept = BackupItem(path, S.KEPT, reason="Missing from the source; the copy is kept.")
            self._catalog.record_item(report.operation_id, kept)
            report.items.append(kept)
        problems = report.count(S.ERROR) + report.count(S.UNSTABLE)
        report.status = OperationStatus.PARTIAL if problems else OperationStatus.COMPLETED

    def _walk(
        self, source: FileSystem, folder: RelativePath, report: BackupReport
    ) -> Iterator[FileEntry]:
        try:
            entries = source.list_directory(folder)
        except SyncForgeError as error:
            if folder == ROOT:
                raise
            item = BackupItem(folder, S.ERROR, reason=f"Folder not readable: {error.message}")
            self._catalog.record_item(report.operation_id, item)
            report.items.append(item)
            return
        for entry in entries:
            if entry.path == MANIFEST_DIRECTORY:
                continue
            if entry.kind is FileKind.DIRECTORY:
                yield from self._walk(source, entry.path, report)
            else:
                yield entry

    # ----- One file ---------------------------------------------------------------

    def _backup_one(
        self,
        entry: FileEntry,
        known: TrackedFile | None,
        source: FileSystem,
        destination: VolumeAdapter,
        root: RelativePath,
    ) -> BackupItem:
        final = _join(root, entry.path)
        operation = self._operation_id
        try:
            if (
                known is not None
                and known.copy_path == final
                and known.source_size_bytes == entry.size_bytes
                and known.source_modified_time_ns == entry.modified_time_ns
                and entry.modified_time_ns is not None
                and self._exists(destination, final)
            ):
                item = BackupItem(entry.path, S.UNCHANGED)
                self._catalog.record_item(operation, item)
                return item
            self._check_fits(entry, destination)
            sha256, copied = self._copy_verified(entry, source, destination, final)
            superseded, installed = self._install(final, sha256, known, destination)
            copied = copied if installed else 0
            same_version = known is not None and known.sha256 == sha256
            backed_up = BackedUpFile(
                source_path=entry.path,
                file_id=known.file_id if known is not None else new_file_id(),
                new_file=known is None,
                version_id=known.version_id
                if same_version and known is not None
                else new_file_version_id(),
                new_version=not same_version,
                sha256=sha256,
                size_bytes=entry.size_bytes,
                source_modified_time_ns=entry.modified_time_ns,
                copy_path=final,
                superseded_copy=superseded,
                bytes_copied=copied,
            )
            self._catalog.record_backed_up(operation, backed_up, at=self._clock())
            return BackupItem(entry.path, S.COPIED if copied else S.UNCHANGED, copied)
        except InsufficientSpaceError:
            raise
        except _Unstable:
            item = BackupItem(entry.path, S.UNSTABLE, reason="The file changed during the copy.")
        except _VerificationFailed:
            item = BackupItem(
                entry.path, S.ERROR, reason="The copy read back differs from the source."
            )
        except SyncForgeError as error:
            item = BackupItem(entry.path, S.ERROR, reason=error.message)
        self._catalog.record_item(operation, item)
        return item

    def _check_fits(self, entry: FileEntry, destination: VolumeAdapter) -> None:
        if self._file_system == "fat32" and entry.size_bytes > FAT32_MAX_FILE_BYTES:
            raise InvalidOperationError("Too large for a FAT32 drive (4 GiB maximum per file).")
        if destination.free_bytes < entry.size_bytes + self._reserve:
            raise InsufficientSpaceError(
                f"Not enough free space on the destination for {entry.path} "
                f"({entry.size_bytes} bytes plus a reserve of {self._reserve})."
            )

    def _copy_verified(
        self,
        entry: FileEntry,
        source: FileSystem,
        destination: VolumeAdapter,
        final: RelativePath,
    ) -> tuple[str, int]:
        """Steps 3 to 5: copy into a temporary file, check stability, read back."""
        self._ensure_directory(destination, parent_of(final))
        part = make_relative_path(f"{final}{PART_SUFFIX}")
        self._remove_if_present(destination, part)
        digest = hashlib.sha256()
        copied = 0
        with source.open_read(entry.path) as reader, destination.open_write(part) as writer:
            while block := reader.read(BLOCK_SIZE):
                digest.update(block)
                writer.write(block)
                copied += len(block)
        after = source.stat(entry.path)
        if (after.size_bytes, after.modified_time_ns) != (entry.size_bytes, entry.modified_time_ns):
            self._remove_if_present(destination, part)
            raise _Unstable
        if copied != entry.size_bytes:
            self._remove_if_present(destination, part)
            raise _Unstable
        check = hashlib.sha256()
        with destination.open_read(part) as stream:
            while block := stream.read(BLOCK_SIZE):
                check.update(block)
        if check.hexdigest() != digest.hexdigest():
            self._remove_if_present(destination, part)
            raise _VerificationFailed
        return digest.hexdigest(), copied

    def _install(
        self,
        final: RelativePath,
        sha256: str,
        known: TrackedFile | None,
        destination: VolumeAdapter,
    ) -> tuple[tuple[RelativePath, RelativePath] | None, bool]:
        """Steps 6 and 7: keep the previous copy, then put the new one in place.

        Returns the copy moved aside (if any) and whether the new file was installed
        (``False`` when identical content was already in place).
        """
        part = make_relative_path(f"{final}{PART_SUFFIX}")
        if not self._exists(destination, final):
            destination.replace(part, final)
            return None, True
        existing_sha = self._hash(destination, final)
        if existing_sha == sha256:
            destination.remove_file(part)  # identical content already in place
            return None, False
        if known is not None and known.copy_path == final and known.sha256 == existing_sha:
            stamp = known.version_created_at
        else:
            stamp = self._clock()  # a file the catalog does not know: kept all the same
        aside = self._free_version_path(destination, self._relative_to_root(final), stamp)
        aside = _join(self._root, aside)
        self._ensure_directory(destination, parent_of(aside))
        destination.replace(final, aside)
        destination.replace(part, final)
        return (final, aside), True

    # ----- Helpers ------------------------------------------------------------------

    def _relative_to_root(self, path: RelativePath) -> RelativePath:
        if self._root == ROOT:
            return path
        return make_relative_path(str(PurePosixPath(path).relative_to(self._root)))

    def _free_version_path(
        self, destination: VolumeAdapter, path: RelativePath, stamp: datetime
    ) -> RelativePath:
        attempt = 1
        while True:
            candidate = version_path(path, stamp, attempt)
            if not self._exists(destination, _join(self._root, candidate)):
                return candidate
            attempt += 1

    @staticmethod
    def _hash(fs: FileSystem, path: RelativePath) -> str:
        digest = hashlib.sha256()
        with fs.open_read(path) as stream:
            while block := stream.read(BLOCK_SIZE):
                digest.update(block)
        return digest.hexdigest()

    @staticmethod
    def _exists(fs: FileSystem, path: RelativePath) -> bool:
        try:
            fs.stat(path)
        except EntryNotFoundError:
            return False
        return True

    def _remove_if_present(self, fs: FileSystem, path: RelativePath) -> None:
        if self._exists(fs, path):
            fs.remove_file(path)

    def _ensure_directory(self, fs: FileSystem, path: RelativePath) -> None:
        if path == ROOT or self._exists(fs, path):
            return
        self._ensure_directory(fs, parent_of(path))
        fs.create_directory(path)

    def _remove_leftovers(self, fs: FileSystem, folder: RelativePath) -> int:
        """Remove temporary files left by an interrupted run (never validated)."""
        removed = 0
        for entry in fs.list_directory(folder):
            if entry.kind is FileKind.DIRECTORY:
                removed += self._remove_leftovers(fs, entry.path)
            elif entry.path.name.endswith(PART_SUFFIX):
                fs.remove_file(entry.path)
                removed += 1
        return removed
