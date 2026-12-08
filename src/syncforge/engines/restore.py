"""Restore engine: bring files back from a drive, verified, never losing a current file (D08).

* A plan is made first (create, replace, identical, blocked) and shown (D08.7).
* Every file is copied into a temporary file next to its target, and finalised
  only if both the copy read from the drive and the temporary file read back
  match the SHA-256 recorded in the catalog (D08.6).
* A file of the computer is replaced only after a protection copy of it was
  made and read back (D08.3); otherwise it is left untouched (blocked).
* Files are handled one by one and journaled; running the same restore again
  skips what is already identical (D08.8).
"""

import contextlib
import hashlib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime

from syncforge.application.errors import (
    EntryNotFoundError,
    InsufficientSpaceError,
    InvalidOperationError,
    SyncForgeError,
)
from syncforge.application.ports.filesystem import FileSystem
from syncforge.application.ports.restores import RestoreLog
from syncforge.application.tasks.protocols import CancellationToken
from syncforge.domain.backups import TrackedFile
from syncforge.domain.entities import FileEntry
from syncforge.domain.enums import FileKind, OperationStatus, RestoreAction, RestoreItemStatus
from syncforge.domain.identifiers import BackupSetId, OperationId, VolumeId
from syncforge.domain.paths import ROOT, RelativePath, make_relative_path, parent_of
from syncforge.domain.restores import PlannedRestore, RestoredItem, RestorePlan, RestoreRequest
from syncforge.domain.volumes import Identification

BLOCK_SIZE = 1024 * 1024
PART_SUFFIX = ".syncforge-part"
RESERVE_BYTES = 64 * 1024**2
A = RestoreAction
S = RestoreItemStatus


def _hash(fs: FileSystem, path: RelativePath) -> str:
    digest = hashlib.sha256()
    with fs.open_read(path) as stream:
        while block := stream.read(BLOCK_SIZE):
            digest.update(block)
    return digest.hexdigest()


def _stat(fs: FileSystem, path: RelativePath) -> FileEntry | None:
    try:
        return fs.stat(path)
    except EntryNotFoundError:
        return None


def plan_restore(
    requests: Iterable[RestoreRequest],
    drive: FileSystem,
    target: FileSystem,
    *,
    free_bytes: int,
    reserve_bytes: int = RESERVE_BYTES,
) -> RestorePlan:
    """Read-only: what restoring these files would do (D08.7)."""
    planned: list[PlannedRestore] = []
    for request in sorted(requests, key=lambda r: str(r.target)):
        planned.append(_plan_one(request, drive, target))
    return RestorePlan(tuple(planned), free_bytes, reserve_bytes)


def _plan_one(request: RestoreRequest, drive: FileSystem, target: FileSystem) -> PlannedRestore:
    try:
        copy = _stat(drive, request.copy_path)
        if copy is None:
            return PlannedRestore(request, A.BLOCKED, "Its copy is not on the drive.")
        if copy.size_bytes != request.size_bytes:
            return PlannedRestore(request, A.BLOCKED, "Its copy on the drive has another size.")
        current = _stat(target, request.target)
        if current is None:
            return PlannedRestore(request, A.CREATE)
        if current.kind is FileKind.DIRECTORY:
            return PlannedRestore(request, A.BLOCKED, "A folder has this name at the destination.")
        if current.size_bytes == request.size_bytes and _hash(target, request.target) == (
            request.sha256
        ):
            return PlannedRestore(request, A.IDENTICAL)
        return PlannedRestore(request, A.REPLACE)
    except SyncForgeError as error:
        return PlannedRestore(request, A.BLOCKED, error.message)


class _NeverCancelled:
    @property
    def is_cancellation_requested(self) -> bool:
        return False


@dataclass(slots=True)
class RestoreReport:
    operation_id: OperationId
    status: OperationStatus = OperationStatus.RUNNING
    items: list[RestoredItem] = field(default_factory=list[RestoredItem])
    note: str | None = None

    def count(self, status: RestoreItemStatus) -> int:
        return sum(1 for item in self.items if item.status is status)

    @property
    def bytes_written(self) -> int:
        return sum(item.bytes_written for item in self.items)


class _Failed(Exception):
    def __init__(self, status: RestoreItemStatus, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


class RestoreEngine:
    def __init__(
        self,
        log: RestoreLog,
        *,
        clock: Callable[[], datetime],
        cancellation: CancellationToken | None = None,
    ) -> None:
        self._log = log
        self._clock = clock
        self._cancellation = cancellation or _NeverCancelled()

    def run(
        self,
        plan: RestorePlan,
        *,
        drive: FileSystem,
        drive_volume_id: VolumeId,
        identification: Identification,
        target: FileSystem,
        protection: FileSystem | None,
        set_id: BackupSetId | None = None,
    ) -> RestoreReport:
        if not identification.writes_allowed or identification.volume_id != drive_volume_id:
            raise InvalidOperationError(
                "The drive is not the recognised volume holding these copies: nothing was done."
            )
        if not plan.enough_space:
            raise InsufficientSpaceError(
                f"Not enough free space at the destination: {plan.space_needed} bytes needed "
                f"(files, protection copies and a reserve), {plan.free_bytes} free."
            )
        report = RestoreReport(self._log.begin_restore(set_id, at=self._clock()))
        try:
            for planned in plan.items:
                if self._cancellation.is_cancellation_requested:
                    report.status = OperationStatus.CANCELLED
                    report.note = "Cancelled between two files; run it again to finish."
                    break
                item = self._one(planned, drive, target, protection)
                self._log.record_restored(report.operation_id, item)
                report.items.append(item)
            else:
                problems = report.count(S.ERROR) + report.count(S.BLOCKED)
                report.status = OperationStatus.PARTIAL if problems else OperationStatus.COMPLETED
        except SyncForgeError as error:
            report.status = OperationStatus.FAILED
            report.note = f"Stopped: {error.message}"
        self._log.finish_restore(
            report.operation_id, report.status, at=self._clock(), note=report.note
        )
        return report

    def _one(
        self,
        planned: PlannedRestore,
        drive: FileSystem,
        target: FileSystem,
        protection: FileSystem | None,
    ) -> RestoredItem:
        request = planned.request
        if planned.action is A.BLOCKED:
            return RestoredItem(request.target, S.BLOCKED, reason=planned.reason)
        if planned.action is A.IDENTICAL:
            return RestoredItem(request.target, S.IDENTICAL)
        part = make_relative_path(f"{request.target}{PART_SUFFIX}")
        try:
            return self._restore(request, part, drive, target, protection)
        except _Failed as failure:
            self._remove(target, part)
            return RestoredItem(request.target, failure.status, reason=failure.reason)
        except SyncForgeError as error:
            self._remove(target, part)
            return RestoredItem(request.target, S.ERROR, reason=error.message)

    def _restore(
        self,
        request: RestoreRequest,
        part: RelativePath,
        drive: FileSystem,
        target: FileSystem,
        protection: FileSystem | None,
    ) -> RestoredItem:
        self._ensure_directory(target, parent_of(request.target))
        self._remove(target, part)
        digest = hashlib.sha256()
        written = 0
        with drive.open_read(request.copy_path) as reader, target.open_write(part) as writer:
            while block := reader.read(BLOCK_SIZE):
                digest.update(block)
                writer.write(block)
                written += len(block)
        if digest.hexdigest() != request.sha256:
            raise _Failed(S.ERROR, "The copy on the drive is damaged (SHA-256 differs).")
        if _hash(target, part) != request.sha256:
            raise _Failed(S.ERROR, "The restored file read back differs; nothing was replaced.")
        current = _stat(target, request.target)
        kept: RelativePath | None = None
        if current is not None:
            current_sha = _hash(target, request.target)
            if current_sha == request.sha256:
                self._remove(target, part)
                return RestoredItem(request.target, S.IDENTICAL)
            kept = self._protect(request.target, current_sha, target, protection)
        target.replace(part, request.target)
        return RestoredItem(request.target, S.RESTORED, written, protection=kept)

    def _protect(
        self,
        path: RelativePath,
        current_sha: str,
        target: FileSystem,
        protection: FileSystem | None,
    ) -> RelativePath:
        """Copy the current file aside and read it back, or refuse to replace it (D08.3)."""
        if protection is None:
            raise _Failed(S.BLOCKED, "No place for a protection copy: the current file is kept.")
        try:
            self._ensure_directory(protection, parent_of(path))
            if _stat(protection, path) is not None:
                raise _Failed(S.BLOCKED, "A protection copy of this file already exists here.")
            with target.open_read(path) as reader, protection.open_write(path) as writer:
                while block := reader.read(BLOCK_SIZE):
                    writer.write(block)
            if _hash(protection, path) != current_sha:
                self._remove(protection, path)
                raise _Failed(S.BLOCKED, "The protection copy could not be verified.")
        except SyncForgeError as error:
            raise _Failed(
                S.BLOCKED, f"No verified protection copy ({error.message}): file kept."
            ) from error
        return path

    @staticmethod
    def _remove(fs: FileSystem, path: RelativePath) -> None:
        with contextlib.suppress(EntryNotFoundError):
            fs.remove_file(path)

    def _ensure_directory(self, fs: FileSystem, path: RelativePath) -> None:
        if path == ROOT or _stat(fs, path) is not None:
            return
        self._ensure_directory(fs, parent_of(path))
        fs.create_directory(path)


def latest_requests(
    tracked: Mapping[RelativePath, TrackedFile],
    destination_root: RelativePath,
    *,
    under: RelativePath | None = None,
) -> list[RestoreRequest]:
    """Latest version of every tracked file (or of one file / folder) of a set.

    A file whose copy is not available still gets a request at its expected place,
    so that the plan reports it blocked instead of silently leaving it out.
    """
    requests: list[RestoreRequest] = []
    for path, known in tracked.items():
        if under is not None and path != under and under not in path.parents:
            continue
        expected = (
            path if destination_root == ROOT else make_relative_path(f"{destination_root}/{path}")
        )
        requests.append(
            RestoreRequest(
                target=path,
                copy_path=known.copy_path or expected,
                sha256=known.sha256,
                size_bytes=known.source_size_bytes,
            )
        )
    return requests
