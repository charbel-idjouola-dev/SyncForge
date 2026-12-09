"""Two-way synchronisation of a computer folder and a drive (D02.4, D02.6, D02-c..e).

Contract (see docs/milestones/06b-two-way.md):

* decisions come from the content of both sides against the base of the last
  synchronisation, never from dates;
* a copy is valid only once read back with the SHA-256 of the source, and the
  source must still be the content seen by the plan;
* nothing is overwritten unseen: the destination must still be what the plan saw;
  the old drive copy goes to ``SyncForge Versions`` of the pair, the old computer
  file is first copied and verified into ``Sync versions`` of the SyncForge folder;
* deletions happen only when asked, and only to a trash (drive: ``SyncForge
  Trash``; computer: ``Sync trash`` after a verified copy);
* a conflict suspends the path until a person chooses (computer, drive or both);
* an unreadable file is never taken for a deletion;
* writes on the drive only when it is recognised with certainty.
"""

import hashlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import PurePosixPath
from uuid import UUID, uuid4

from syncforge.application.errors import (
    EntryNotFoundError,
    InvalidOperationError,
    SyncForgeError,
)
from syncforge.application.ports.filesystem import FileSystem
from syncforge.application.ports.sync import KeptCopy, SyncCatalog, SyncPair, SyncRunItem
from syncforge.application.tasks.protocols import CancellationToken
from syncforge.domain.entities import FileEntry
from syncforge.domain.enums import ConflictChoice, FileKind, SyncAction
from syncforge.domain.paths import ROOT, RelativePath, make_relative_path, parent_of
from syncforge.domain.sync import (
    PlannedSync,
    SideState,
    SyncBase,
    SyncConflict,
    SyncPlan,
    decide,
    find_moves,
)
from syncforge.domain.volumes import Identification
from syncforge.engines.backup import PART_SUFFIX, TRASH_FOLDER, VERSIONS_FOLDER, version_path
from syncforge.engines.scanner import hash_file

BLOCK_SIZE = 1024 * 1024
SYNC_VERSIONS = "Sync versions"
SYNC_TRASH = "Sync trash"
A = SyncAction


class _Changed(Exception):
    """A side is no longer what the plan saw: nothing is done for this path."""


@dataclass(slots=True)
class DriveCheck:
    verified: int = 0
    damaged: list[RelativePath] = field(default_factory=list[RelativePath])
    missing: list[RelativePath] = field(default_factory=list[RelativePath])
    edited: list[RelativePath] = field(default_factory=list[RelativePath])


@dataclass(frozen=True, slots=True)
class SyncItem:
    path: RelativePath
    action: SyncAction
    done: bool
    note: str | None = None


@dataclass(slots=True)
class SyncReport:
    items: list[SyncItem] = field(default_factory=list[SyncItem])
    bytes_copied: int = 0
    cancelled: bool = False
    leftovers_removed: int = 0

    def count(self, action: SyncAction, *, done: bool = True) -> int:
        return sum(1 for i in self.items if i.action is action and i.done is done)

    @property
    def failed(self) -> list[SyncItem]:
        return [i for i in self.items if not i.done and i.action not in _WAITING]


_WAITING = (A.CONFLICT, A.DELETE_ON_KEY, A.DELETE_ON_PC)
"""Actions that wait for a person: not done, but not failures either."""


class _NeverCancelled:
    @property
    def is_cancellation_requested(self) -> bool:
        return False


def conflict_name(path: RelativePath, at: datetime, attempt: int = 1) -> RelativePath:
    """``name (key YYYY-MM-DD).ext``: the drive's version kept beside the other (D02-e)."""
    pure = PurePosixPath(path)
    label = f"key {at:%Y-%m-%d}" + (f" {attempt}" if attempt > 1 else "")
    name = f"{pure.stem} ({label}){pure.suffix}" if pure.stem else f"{pure.name} ({label})"
    return make_relative_path(str(pure.with_name(name)))


class TwoWaySync:
    def __init__(
        self,
        catalog: SyncCatalog,
        *,
        clock: Callable[[], datetime],
        cancellation: CancellationToken | None = None,
    ) -> None:
        self._catalog = catalog
        self._clock = clock
        self._cancellation = cancellation or _NeverCancelled()

    # ----- Planning -----------------------------------------------------------------

    def plan(self, pair: SyncPair, pc: FileSystem, key: FileSystem) -> SyncPlan:
        base = self._catalog.base(pair.id)
        unreadable: list[tuple[RelativePath, str]] = []
        pc_entries = dict(self._walk(pc, ROOT, ROOT, unreadable, top_level_skip=()))
        key_entries = dict(
            self._walk(
                key,
                pair.key_root,
                pair.key_root,
                unreadable,
                top_level_skip=(VERSIONS_FOLDER, TRASH_FOLDER),
            )
        )
        items: list[PlannedSync] = []
        skipped = {path for path, _ in unreadable}
        for path in sorted(set(base) | set(pc_entries) | set(key_entries), key=str):
            if path in skipped or any(p in skipped for p in path.parents):
                continue
            known = base.get(path)
            states: list[SideState | None] = []
            for fs, entries, is_pc in ((pc, pc_entries, True), (key, key_entries, False)):
                entry = entries.get(path)
                if entry is None:
                    states.append(None)
                    continue
                state = self._state(fs, entry, known, is_pc)
                if state is None:
                    unreadable.append((path, "could not be read"))
                    break
                states.append(state)
            if len(states) < 2:
                continue
            items.append(decide(path, known, states[0], states[1]))
        return SyncPlan(tuple(find_moves(items)), tuple(unreadable))

    def _walk(
        self,
        fs: FileSystem,
        folder: RelativePath,
        root: RelativePath,
        unreadable: list[tuple[RelativePath, str]],
        *,
        top_level_skip: tuple[str, ...],
    ) -> Iterator[tuple[RelativePath, FileEntry]]:
        try:
            entries = fs.list_directory(folder)
        except EntryNotFoundError:
            if folder == root:
                return
            raise
        except SyncForgeError as error:
            if folder == root:
                raise
            unreadable.append((_relative(folder, root), f"folder not readable: {error.message}"))
            return
        for entry in entries:
            if folder == root and entry.path.name in top_level_skip:
                continue
            if entry.kind is FileKind.DIRECTORY:
                yield from self._walk(fs, entry.path, root, unreadable, top_level_skip=())
            elif not entry.path.name.endswith(PART_SUFFIX):
                yield _relative(entry.path, root), entry

    @staticmethod
    def _state(
        fs: FileSystem, entry: FileEntry, known: SyncBase | None, is_pc: bool
    ) -> SideState | None:
        size, mtime = entry.size_bytes, entry.modified_time_ns
        trusted = known is not None and (is_pc or not known.key_suspect)
        if known is not None and trusted and mtime is not None:
            base_size = known.pc_size_bytes if is_pc else known.key_size_bytes
            base_time = known.pc_modified_time_ns if is_pc else known.key_modified_time_ns
            if (size, mtime) == (base_size, base_time):
                return SideState(size, mtime, known.sha256)
        hashed = hash_file(fs, entry)
        return None if hashed.sha256 is None else SideState(size, mtime, hashed.sha256)

    # ----- Running ------------------------------------------------------------------

    def run(
        self,
        pair: SyncPair,
        plan: SyncPlan,
        *,
        pc: FileSystem,
        key: FileSystem,
        pc_store: FileSystem,
        identification: Identification,
        apply_deletions: bool,
    ) -> SyncReport:
        self._check_drive(pair, identification)
        run_id = self._catalog.begin_run(pair.id, at=self._clock())
        report = SyncReport()
        try:
            self._run(pair, plan, report, pc, key, pc_store, apply_deletions)
        except BaseException as error:
            self._finish_run(run_id, report, "failed", f"Stopped by an error: {error}")
            raise
        if report.cancelled:
            status = "cancelled"
        elif report.failed:
            status = "partial"
        else:
            status = "completed"
        self._finish_run(run_id, report, status, None)
        return report

    def _finish_run(self, run_id: UUID, report: SyncReport, status: str, note: str | None) -> None:
        self._catalog.finish_run(
            run_id,
            status=status,
            items=[
                SyncRunItem(i.path, i.action, i.done, i.note)
                for i in report.items
                if i.action not in (A.CONVERGED, A.FORGET)
            ],
            bytes_copied=report.bytes_copied,
            note=note,
            at=self._clock(),
        )

    def _run(
        self,
        pair: SyncPair,
        plan: SyncPlan,
        report: SyncReport,
        pc: FileSystem,
        key: FileSystem,
        pc_store: FileSystem,
        apply_deletions: bool,
    ) -> None:
        report.leftovers_removed = _remove_leftovers(pc, ROOT) + _remove_leftovers(
            key, pair.key_root
        )
        conflicts = self._catalog.open_conflicts(pair.id)
        for item in plan.items:
            if self._cancellation.is_cancellation_requested:
                report.cancelled = True
                break
            try:
                done, note = self._apply(pair, item, report, pc, key, pc_store, apply_deletions)
            except _Changed as changed:
                done, note = False, f"changed since the plan: {changed}"
            except SyncForgeError as error:
                done, note = False, error.message
            if item.path in conflicts and item.action is not A.CONFLICT and done:
                self._catalog.close_conflict(pair.id, item.path, None, at=self._clock())
            if item.action is not A.NONE:
                report.items.append(SyncItem(item.path, item.action, done, note or item.note))

    def _apply(
        self,
        pair: SyncPair,
        item: PlannedSync,
        report: SyncReport,
        pc: FileSystem,
        key: FileSystem,
        pc_store: FileSystem,
        apply_deletions: bool,
    ) -> tuple[bool, str | None]:
        path, now = item.path, self._clock()
        key_path = _join(pair.key_root, path)
        match item.action:
            case A.NONE | A.CONVERGED:
                assert item.pc is not None and item.key is not None
                if item.action is A.CONVERGED or _stats_differ(item):
                    self._set_base(pair, path, item.pc, item.key)
                return True, None
            case A.FORGET:
                self._catalog.remove_base(pair.id, path)
                return True, None
            case A.CONFLICT:
                assert item.pc is not None and item.key is not None
                self._catalog.open_conflict(
                    pair.id, SyncConflict(path, item.pc.sha256, item.key.sha256), at=now
                )
                return False, "conflict: changed differently on both sides, waiting for you"
            case A.TO_KEY:
                assert item.pc is not None
                installed = self._copy(
                    pc, path, item.pc, key, key_path, item.key, report,
                    protect=lambda seen: self._aside_on_key(pair, key, path, now, seen),
                )  # fmt: skip
                self._set_base(pair, path, item.pc, installed)
                return True, None
            case A.REPAIR_KEY:
                assert item.pc is not None
                installed = self._copy(
                    pc, path, item.pc, key, key_path, item.key, report,
                    protect=lambda _: self._aside_on_key(pair, key, path, now, None),
                )  # fmt: skip
                self._set_base(pair, path, item.pc, installed)
                return True, "damaged drive copy set aside, replaced from the computer"
            case A.MOVE_ON_KEY | A.MOVE_ON_PC:
                return self._move(pair, item, pc, key)
            case A.TO_PC:
                assert item.key is not None
                installed = self._copy(
                    key, key_path, item.key, pc, path, item.pc, report,
                    protect=lambda _: self._protect_on_pc(pair, pc, path, pc_store, SYNC_VERSIONS),
                )  # fmt: skip
                self._set_base(pair, path, installed, item.key)
                return True, None
            case A.DELETE_ON_KEY:
                if not apply_deletions:
                    return False, "deleted on the computer: proposed, the drive copy is kept"
                assert item.key is not None
                _expect(key, key_path, item.key)
                aside = self._free(key, pair.key_root, path, now, TRASH_FOLDER, "d")
                _ensure_directory(key, parent_of(aside))
                key.replace(key_path, aside)
                if item.base is None or not item.base.key_suspect:
                    self._record_kept(pair, path, aside, item.key, "trash", now)
                self._catalog.remove_base(pair.id, path)
                return True, f"drive copy moved to {TRASH_FOLDER}"
            case A.DELETE_ON_PC:
                if not apply_deletions:
                    return False, "deleted on the drive: proposed, the computer file is kept"
                assert item.pc is not None
                _expect(pc, path, item.pc)
                self._protect_on_pc(pair, pc, path, pc_store, SYNC_TRASH)
                pc.remove_file(path)
                self._catalog.remove_base(pair.id, path)
                return True, f"computer file moved to {SYNC_TRASH}"

    # ----- Conflicts ----------------------------------------------------------------

    def resolve(
        self,
        pair: SyncPair,
        path: RelativePath,
        choice: ConflictChoice,
        *,
        pc: FileSystem,
        key: FileSystem,
        pc_store: FileSystem,
        identification: Identification,
    ) -> RelativePath | None:
        """Apply a person's choice; returns the new name of the drive's version for BOTH."""
        self._check_drive(pair, identification)
        conflict = self._catalog.open_conflicts(pair.id).get(path)
        if conflict is None:
            raise InvalidOperationError(f"No open conflict on {path}.")
        key_path = _join(pair.key_root, path)
        pc_state, key_state = _current(pc, path), _current(key, key_path)
        if (
            pc_state is None
            or key_state is None
            or (pc_state.sha256, key_state.sha256) != (conflict.pc_sha256, conflict.key_sha256)
        ):
            raise InvalidOperationError(
                "The file changed since the conflict was found: synchronise again first."
            )
        now, report, renamed = self._clock(), SyncReport(), None
        if choice is ConflictChoice.PC:
            installed = self._copy(
                pc, path, pc_state, key, key_path, key_state, report,
                protect=lambda seen: self._aside_on_key(pair, key, path, now, seen),
            )  # fmt: skip
            self._set_base(pair, path, pc_state, installed)
        elif choice is ConflictChoice.KEY:
            installed = self._copy(
                key, key_path, key_state, pc, path, pc_state, report,
                protect=lambda _: self._protect_on_pc(pair, pc, path, pc_store, SYNC_VERSIONS),
            )  # fmt: skip
            self._set_base(pair, path, installed, key_state)
        else:
            renamed = self._free_conflict_name(pair, pc, key, path, now)
            new_key_path = _join(pair.key_root, renamed)
            on_pc = self._copy(key, key_path, key_state, pc, renamed, None, report)
            key.replace(key_path, new_key_path)
            moved = _current(key, new_key_path)
            assert moved is not None
            self._set_base(pair, renamed, on_pc, moved)
            on_key = self._copy(pc, path, pc_state, key, key_path, None, report)
            self._set_base(pair, path, pc_state, on_key)
        self._catalog.close_conflict(pair.id, path, choice, at=now)
        return renamed

    def _free_conflict_name(
        self, pair: SyncPair, pc: FileSystem, key: FileSystem, path: RelativePath, at: datetime
    ) -> RelativePath:
        base = self._catalog.base(pair.id)
        attempt = 1
        while True:
            candidate = conflict_name(path, at, attempt)
            if (
                candidate not in base
                and not _exists(pc, candidate)
                and not _exists(key, _join(pair.key_root, candidate))
            ):
                return candidate
            attempt += 1

    # ----- One verified copy --------------------------------------------------------

    def _copy(
        self,
        source: FileSystem,
        source_path: RelativePath,
        expected: SideState,
        destination: FileSystem,
        final: RelativePath,
        destination_seen: SideState | None,
        report: SyncReport,
        *,
        protect: Callable[[SideState], None] | None = None,
    ) -> SideState:
        """Copy, check the source did not change, read back, then install.

        The destination must still be what the plan saw (absent, or the content
        ``destination_seen``); a file there is protected by ``protect`` first.
        """
        _ensure_directory(destination, parent_of(final))
        part = make_relative_path(f"{final}{PART_SUFFIX}")
        _remove_if_present(destination, part)
        digest, copied = hashlib.sha256(), 0
        try:
            with source.open_read(source_path) as reader, destination.open_write(part) as writer:
                while block := reader.read(BLOCK_SIZE):
                    digest.update(block)
                    writer.write(block)
                    copied += len(block)
            after = source.stat(source_path)
            if (after.size_bytes, after.modified_time_ns) != (
                expected.size_bytes,
                expected.modified_time_ns,
            ) or digest.hexdigest() != expected.sha256:
                raise _Changed("the source")
            if _hash(destination, part) != expected.sha256:
                raise SyncForgeError("The copy read back differs from the source.")
            existing = _current(destination, final)
            if destination_seen is None and existing is not None:
                if existing.sha256 != expected.sha256:
                    raise _Changed("a file appeared at the destination")
                destination.remove_file(part)
                return existing
            if destination_seen is not None:
                if existing is None or existing.sha256 != destination_seen.sha256:
                    raise _Changed("the destination")
                if protect is None:
                    raise InvalidOperationError("Refusing to replace a file without protection.")
                protect(existing)
            destination.replace(part, final)
        finally:
            _remove_if_present(destination, part)
        report.bytes_copied += copied
        installed = destination.stat(final)
        return SideState(installed.size_bytes, installed.modified_time_ns, expected.sha256)

    def _aside_on_key(
        self,
        pair: SyncPair,
        key: FileSystem,
        path: RelativePath,
        at: datetime,
        seen: SideState | None,
    ) -> None:
        """Move the drive copy to SyncForge Versions; ``seen`` None: a damaged copy,
        set aside but not followed (never offered as a version)."""
        aside = self._free(key, pair.key_root, path, at, VERSIONS_FOLDER, "v")
        _ensure_directory(key, parent_of(aside))
        key.replace(_join(pair.key_root, path), aside)
        if seen is not None:
            self._record_kept(pair, path, aside, seen, "version", at)

    def _record_kept(
        self,
        pair: SyncPair,
        path: RelativePath,
        copy_path: RelativePath,
        state: SideState,
        kind: str,
        at: datetime,
    ) -> None:
        self._catalog.record_kept(
            pair.id, KeptCopy(uuid4(), path, copy_path, state.sha256, state.size_bytes, kind, at)
        )

    def _move(
        self, pair: SyncPair, item: PlannedSync, pc: FileSystem, key: FileSystem
    ) -> tuple[bool, str | None]:
        """Reproduce a certain move by a rename on the other side (D07-b): no copy."""
        old, new = item.moved_from, item.path
        assert old is not None and item.pc is not None and item.key is not None
        on_key = item.action is A.MOVE_ON_KEY
        fs = key if on_key else pc
        source = _join(pair.key_root, old) if on_key else old
        target = _join(pair.key_root, new) if on_key else new
        _expect(fs, source, item.key if on_key else item.pc)
        if _exists(fs, target):
            raise _Changed("a file appeared at the new place")
        _ensure_directory(fs, parent_of(target))
        fs.replace(source, target)
        moved = fs.stat(target)
        state = SideState(moved.size_bytes, moved.modified_time_ns, item.pc.sha256)
        self._catalog.remove_base(pair.id, old)
        self._set_base(pair, new, item.pc if on_key else state, state if on_key else item.key)
        return True, f"moved from {old}"

    # ----- Drive check and clean-up (D04.2, D03) ------------------------------------

    def check_drive(self, pair: SyncPair, key: FileSystem) -> DriveCheck:
        """Read back the drive files of a pair (read-only on the drive).

        A file whose size and time are those of the last synchronisation but whose
        content differs is **damaged**: marked, so the next synchronisation repairs
        it from the computer. A file with another time was edited on the drive: it
        is left to the synchronisation.
        """
        check = DriveCheck()
        for path, entry in sorted(self._catalog.base(pair.id).items(), key=lambda i: str(i[0])):
            if self._cancellation.is_cancellation_requested:
                break
            key_path = _join(pair.key_root, path)
            try:
                found = key.stat(key_path)
            except EntryNotFoundError:
                check.missing.append(key_path)
                continue
            if (found.size_bytes, found.modified_time_ns) != (
                entry.key_size_bytes,
                entry.key_modified_time_ns,
            ):
                check.edited.append(key_path)
                continue
            try:
                good = _hash(key, key_path) == entry.sha256
            except SyncForgeError:
                good = False
            if good:
                check.verified += 1
            else:
                check.damaged.append(key_path)
                self._catalog.mark_key_suspect(pair.id, path)
        for kept in self._catalog.kept(pair.id):
            try:
                good = _hash(key, kept.copy_path) == kept.sha256
            except EntryNotFoundError:
                check.missing.append(kept.copy_path)
                continue
            except SyncForgeError:
                good = False
            if good:
                check.verified += 1
            else:
                check.damaged.append(kept.copy_path)
        return check

    def delete_kept(
        self, pair: SyncPair, copies: list[KeptCopy], key: FileSystem
    ) -> tuple[list[KeptCopy], list[tuple[KeptCopy, str]]]:
        """Delete old drive copies chosen by the retention rules, each checked again."""
        deleted: list[KeptCopy] = []
        skipped: list[tuple[KeptCopy, str]] = []
        for copy in copies:
            try:
                entry = key.stat(copy.copy_path)
                if entry.size_bytes != copy.size_bytes or _hash(key, copy.copy_path) != copy.sha256:
                    skipped.append((copy, "content differs from the catalog: kept"))
                    continue
                key.remove_file(copy.copy_path)
            except SyncForgeError as error:
                skipped.append((copy, error.message))
                continue
            self._catalog.mark_kept_deleted(copy.id, at=self._clock())
            deleted.append(copy)
        return deleted, skipped

    def _protect_on_pc(
        self,
        pair: SyncPair,
        pc: FileSystem,
        path: RelativePath,
        store: FileSystem,
        folder: str,
    ) -> None:
        """Verified copy of a computer file into the SyncForge folder (D02-c)."""
        root = make_relative_path(f"{folder}/{pair.name}")
        marker = "d" if folder == SYNC_TRASH else "v"
        target = self._free(store, root, path, self._clock(), None, marker)
        state = _current(pc, path)
        if state is None:
            raise _Changed("the computer file disappeared")
        entry = pc.stat(path)
        self._copy(pc, path, state, store, target, None, SyncReport())
        if (entry.size_bytes, entry.modified_time_ns) != (
            state.size_bytes,
            state.modified_time_ns,
        ):
            raise _Changed("the computer file")

    @staticmethod
    def _free(
        fs: FileSystem,
        root: RelativePath,
        path: RelativePath,
        at: datetime,
        folder: str | None,
        marker: str,
    ) -> RelativePath:
        attempt = 1
        while True:
            relative = version_path(path, at, attempt, folder=folder or ".", marker=marker)
            candidate = _join(root, relative)
            if not _exists(fs, candidate):
                return candidate
            attempt += 1

    def _set_base(self, pair: SyncPair, path: RelativePath, pc: SideState, key: SideState) -> None:
        entry = SyncBase(
            path,
            pc.sha256,
            pc.size_bytes,
            pc.modified_time_ns,
            key.size_bytes,
            key.modified_time_ns,
        )
        self._catalog.set_base(pair.id, entry, at=self._clock())

    @staticmethod
    def _check_drive(pair: SyncPair, identification: Identification) -> None:
        if not identification.writes_allowed or identification.volume_id != pair.volume_id:
            raise InvalidOperationError(
                "The drive is not recognised with certainty: nothing is written."
            )


# ----- Helpers --------------------------------------------------------------------------


def _join(root: RelativePath, path: RelativePath) -> RelativePath:
    if root == ROOT:
        return path
    return make_relative_path(str(PurePosixPath(root, path)))


def _relative(path: RelativePath, root: RelativePath) -> RelativePath:
    if root == ROOT:
        return path
    return make_relative_path(str(PurePosixPath(path).relative_to(root)))


def _stats_differ(item: PlannedSync) -> bool:
    base, pc, key = item.base, item.pc, item.key
    if base is None or pc is None or key is None:
        return True
    return (pc.size_bytes, pc.modified_time_ns, key.size_bytes, key.modified_time_ns) != (
        base.pc_size_bytes,
        base.pc_modified_time_ns,
        base.key_size_bytes,
        base.key_modified_time_ns,
    )


def _hash(fs: FileSystem, path: RelativePath) -> str:
    digest = hashlib.sha256()
    with fs.open_read(path) as stream:
        while block := stream.read(BLOCK_SIZE):
            digest.update(block)
    return digest.hexdigest()


def _current(fs: FileSystem, path: RelativePath) -> SideState | None:
    try:
        entry = fs.stat(path)
    except EntryNotFoundError:
        return None
    return SideState(entry.size_bytes, entry.modified_time_ns, _hash(fs, path))


def _expect(fs: FileSystem, path: RelativePath, seen: SideState) -> None:
    current = _current(fs, path)
    if current is None or current.sha256 != seen.sha256:
        raise _Changed(str(path))


def _exists(fs: FileSystem, path: RelativePath) -> bool:
    try:
        fs.stat(path)
    except EntryNotFoundError:
        return False
    return True


def _remove_if_present(fs: FileSystem, path: RelativePath) -> None:
    if _exists(fs, path):
        fs.remove_file(path)


def _ensure_directory(fs: FileSystem, path: RelativePath) -> None:
    if path == ROOT or _exists(fs, path):
        return
    _ensure_directory(fs, parent_of(path))
    fs.create_directory(path)


def _remove_leftovers(fs: FileSystem, folder: RelativePath) -> int:
    """Temporary files of an interrupted run (never validated)."""
    try:
        entries = fs.list_directory(folder)
    except EntryNotFoundError:
        return 0
    removed = 0
    for entry in entries:
        if entry.kind is FileKind.DIRECTORY:
            removed += _remove_leftovers(fs, entry.path)
        elif entry.path.name.endswith(PART_SUFFIX):
            fs.remove_file(entry.path)
            removed += 1
    return removed
