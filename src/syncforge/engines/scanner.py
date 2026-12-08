"""Scanner: walk a folder of a volume and record what changed (D04.1, D04.3).

For each file, the previous observation of the same path decides the work:

* same size and modification time as before, hash known: the hash is **reused**;
* otherwise the SHA-256 is **computed** in blocks, and only kept if the file did
  not change while it was read.

Verdicts: new, unchanged, modified, missing, moved, unreadable. A path seen
before and absent now is **missing**: it is reported, never deleted. A new path
whose content matches exactly one missing path (and no other new path) is a
**probable move** and keeps the same file identity; any ambiguity keeps the
paths separate.

An interrupted scan stores what it saw, but creates no identity, reports nothing
missing and is never used as the reference of the next scan.
"""

import hashlib
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime

from syncforge.application.errors import SyncForgeError
from syncforge.application.ports.filesystem import FileSystem
from syncforge.application.ports.scans import ScanCatalog
from syncforge.application.tasks.protocols import CancellationToken
from syncforge.application.volumes.manifest_codec import MANIFEST_DIRECTORY
from syncforge.domain.entities import FileEntry
from syncforge.domain.enums import FileKind, HashSource, ScanStatus, ScanVerdict
from syncforge.domain.identifiers import ScanId, VolumeId, new_file_id, new_file_version_id
from syncforge.domain.paths import ROOT, RelativePath
from syncforge.domain.scans import FileObservation, NewVersion

BLOCK_SIZE = 1024 * 1024

SYSTEM_FOLDERS = frozenset({"system volume information", "$recycle.bin", "recycler"})
"""Folders the operating system keeps at the root of a volume: never user data."""
V = ScanVerdict


def is_excluded(path: RelativePath) -> bool:
    """Paths a scan never follows: SyncForge's folder and system folders at the root."""
    first = path.parts[0]
    return first == MANIFEST_DIRECTORY.name or (
        len(path.parts) > 1 and first.casefold() in SYSTEM_FOLDERS
    )


class _NeverCancelled:
    @property
    def is_cancellation_requested(self) -> bool:
        return False


@dataclass(slots=True)
class ScanReport:
    scan_id: ScanId
    status: ScanStatus
    counts: Counter[ScanVerdict] = field(default_factory=Counter[ScanVerdict])
    bytes_hashed: int = 0
    hashes_reused: int = 0


@dataclass(frozen=True, slots=True)
class _Hashed:
    sha256: str | None
    note: str | None


def hash_file(fs: FileSystem, entry: FileEntry) -> _Hashed:
    """SHA-256 of a file, valid only if size and time did not change meanwhile."""
    digest = hashlib.sha256()
    try:
        with fs.open_read(entry.path) as stream:
            while block := stream.read(BLOCK_SIZE):
                digest.update(block)
        after = fs.stat(entry.path)
    except SyncForgeError as error:
        return _Hashed(None, f"Could not read: {error.message}")
    if (after.size_bytes, after.modified_time_ns) != (entry.size_bytes, entry.modified_time_ns):
        return _Hashed(None, "The file changed while it was being read.")
    return _Hashed(digest.hexdigest(), None)


class Scanner:
    def __init__(
        self,
        fs: FileSystem,
        catalog: ScanCatalog,
        *,
        clock: Callable[[], datetime],
        cancellation: CancellationToken | None = None,
    ) -> None:
        self._fs = fs
        self._catalog = catalog
        self._clock = clock
        self._cancellation = cancellation or _NeverCancelled()

    def scan(self, volume_id: VolumeId, root: RelativePath = ROOT) -> ScanReport:
        reference = self._catalog.reference(volume_id, root)
        scan_id = self._catalog.begin_scan(volume_id, root, at=self._clock())
        report = ScanReport(scan_id, ScanStatus.RUNNING)
        observations: dict[RelativePath, FileObservation] = {}
        interrupted = False
        try:
            for item in self._walk(root, observations):
                if self._cancellation.is_cancellation_requested:
                    interrupted = True
                    break
                observations[item.path] = self._observe(item, reference.get(item.path), report)
        except SyncForgeError:
            report.status = ScanStatus.FAILED
            self._catalog.finish_scan(
                scan_id, status=report.status, observations=(), new_versions=(), at=self._clock()
            )
            raise
        if interrupted:
            stored = [replace(o, file_id=None, version_id=None) for o in observations.values()]
            report.status = ScanStatus.INTERRUPTED
            new_versions: list[NewVersion] = []
        else:
            stored, new_versions = self._conclude(observations, reference)
            report.status = ScanStatus.COMPLETED
        report.counts = Counter(o.verdict for o in stored)
        self._catalog.finish_scan(
            scan_id,
            status=report.status,
            observations=stored,
            new_versions=new_versions,
            at=self._clock(),
        )
        return report

    # ----- Walking ----------------------------------------------------------------

    def _walk(
        self, folder: RelativePath, observations: dict[RelativePath, FileObservation]
    ) -> Iterator[FileEntry]:
        try:
            entries = self._fs.list_directory(folder)
        except SyncForgeError as error:
            if folder != ROOT:
                observations[folder] = FileObservation(
                    folder, V.UNREADABLE, note=f"Folder not readable: {error.message}"
                )
            else:
                raise
            return
        for entry in entries:
            if entry.path == MANIFEST_DIRECTORY:
                continue  # SyncForge's own folder is never scanned
            if (
                folder == ROOT
                and entry.kind is FileKind.DIRECTORY
                and entry.path.name.casefold() in SYSTEM_FOLDERS
            ):
                continue
            if entry.kind is FileKind.DIRECTORY:
                yield from self._walk(entry.path, observations)
            else:
                yield entry

    # ----- One file ---------------------------------------------------------------

    def _observe(
        self, entry: FileEntry, previous: FileObservation | None, report: ScanReport
    ) -> FileObservation:
        size, mtime = entry.size_bytes, entry.modified_time_ns
        if (
            previous is not None
            and previous.sha256 is not None
            and previous.size_bytes == size
            and previous.modified_time_ns == mtime
            and mtime is not None
        ):
            report.hashes_reused += 1
            return FileObservation(
                entry.path,
                V.UNCHANGED,
                size,
                mtime,
                previous.sha256,
                HashSource.REUSED,
                previous.file_id,
                previous.version_id,
            )
        hashed = hash_file(self._fs, entry)
        if hashed.sha256 is None:
            return FileObservation(entry.path, V.UNREADABLE, size, mtime, note=hashed.note)
        report.bytes_hashed += size
        if previous is None or previous.file_id is None:
            verdict = V.NEW
        elif previous.sha256 == hashed.sha256:
            verdict = V.UNCHANGED
        else:
            verdict = V.MODIFIED
        same = verdict is V.UNCHANGED and previous is not None
        return FileObservation(
            entry.path,
            verdict,
            size,
            mtime,
            hashed.sha256,
            HashSource.COMPUTED,
            previous.file_id if previous is not None and verdict is not V.NEW else None,
            previous.version_id if same and previous is not None else None,
        )

    # ----- After a complete walk ------------------------------------------------------

    def _conclude(
        self,
        seen: dict[RelativePath, FileObservation],
        reference: Mapping[RelativePath, FileObservation],
    ) -> tuple[list[FileObservation], list[NewVersion]]:
        missing = {
            path: old
            for path, old in reference.items()
            if path not in seen and old.file_id is not None and not is_excluded(path)
        }
        moves = self._probable_moves(seen, missing)
        result: list[FileObservation] = []
        new_versions: list[NewVersion] = []
        for path, observation in seen.items():
            current = observation
            if path in moves:
                origin = missing[moves[path]]
                current = replace(
                    observation,
                    verdict=V.MOVED,
                    file_id=origin.file_id,
                    version_id=origin.version_id,
                    moved_from=moves[path],
                )
            elif observation.verdict in (V.NEW, V.MODIFIED) and observation.sha256 is not None:
                file_id = observation.file_id or new_file_id()
                version_id = new_file_version_id()
                new_versions.append(
                    NewVersion(
                        version_id,
                        file_id,
                        observation.size_bytes or 0,
                        observation.modified_time_ns,
                        observation.sha256,
                        new_file=observation.file_id is None,
                    )
                )
                current = replace(observation, file_id=file_id, version_id=version_id)
            result.append(current)
        moved_origins = set(moves.values())
        for path, old in missing.items():
            if path not in moved_origins:
                result.append(
                    FileObservation(
                        path,
                        V.MISSING,
                        old.size_bytes,
                        old.modified_time_ns,
                        old.sha256,
                        None if old.sha256 is None else HashSource.REUSED,
                        old.file_id,
                        old.version_id,
                    )
                )
        return sorted(result, key=lambda o: str(o.path)), new_versions

    @staticmethod
    def _probable_moves(
        seen: dict[RelativePath, FileObservation],
        missing: dict[RelativePath, FileObservation],
    ) -> dict[RelativePath, RelativePath]:
        """New path -> missing path, only when the match is unique on both sides."""
        new_by_content: defaultdict[tuple[str, int], list[RelativePath]] = defaultdict(list)
        for path, observation in seen.items():
            if observation.verdict is V.NEW and observation.sha256 is not None:
                new_by_content[(observation.sha256, observation.size_bytes or 0)].append(path)
        gone_by_content: defaultdict[tuple[str, int], list[RelativePath]] = defaultdict(list)
        for path, old in missing.items():
            if old.sha256 is not None:
                gone_by_content[(old.sha256, old.size_bytes or 0)].append(path)
        moves: dict[RelativePath, RelativePath] = {}
        for content, new_paths in new_by_content.items():
            gone = gone_by_content.get(content, [])
            if len(new_paths) == 1 and len(gone) == 1:
                moves[new_paths[0]] = gone[0]
        return moves
