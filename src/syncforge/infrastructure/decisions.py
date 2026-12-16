"""Decisions waiting for the owner, and carrying them out (D02-b, D02-e, D09.3).

The desktop application calls this module; it never touches files or the catalog
itself. Every action keeps the protections of the lab: only a removable drive
recognised with certainty is written, an old file is always kept (SyncForge
Versions, SyncForge Trash, Sync versions, Sync trash), the recovery files are
rewritten after each change. Each call opens its own catalog connection, so that
an action can run in a background thread.
"""

import shutil
import sqlite3
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from uuid import UUID

import syncforge
from syncforge.application.errors import SyncForgeError
from syncforge.application.ports.sync import SyncPair
from syncforge.application.ports.volumes import ProbedVolume, VolumeProbe
from syncforge.application.reports import DecisionKind
from syncforge.domain.backups import BackupSet
from syncforge.domain.enums import ConflictChoice, SetPolicy, SyncAction
from syncforge.domain.identifiers import VolumeId, new_volume_id
from syncforge.domain.paths import RelativePath
from syncforge.domain.sync import SyncPlan
from syncforge.domain.volumes import Identification
from syncforge.engines.backup import BackupEngine
from syncforge.engines.mirror import MirrorPlan, plan_mirror
from syncforge.engines.two_way import TwoWaySync
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import open_catalog
from syncforge.infrastructure.catalog.decision_log import SqliteDecisionLog
from syncforge.infrastructure.catalog.exclusions import SqliteExclusions
from syncforge.infrastructure.catalog.following import SqliteFollowing
from syncforge.infrastructure.catalog.sync import SqliteSyncCatalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.exclusions import ExcludingFolder, without_excluded
from syncforge.infrastructure.platform.common.connected import (
    adapter_for,
    identify_connected,
    refresh_recovery_files,
)
from syncforge.infrastructure.platform.common.external_drives import may_hold_copies
from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter

A = SyncAction


class Side(StrEnum):
    COMPUTER = "computer"
    DRIVE = "drive"


@dataclass(frozen=True, slots=True)
class FileState:
    size_bytes: int
    modified_at: datetime


@dataclass(frozen=True, slots=True)
class ConflictView:
    folder: str
    path: RelativePath
    drive_label: str
    drive_connected: bool
    """Connected and recognised with certainty: the conflict can be settled now."""
    computer: FileState | None
    drive: FileState | None
    """``None`` when the file is missing on that side or the drive is away."""


@dataclass(frozen=True, slots=True)
class FolderView:
    """A mirror or a two-way folder, whose deletions wait for a confirmation."""

    name: str
    policy: SetPolicy
    drive_label: str
    drive_connected: bool


@dataclass(frozen=True, slots=True)
class Deletion:
    path: RelativePath
    deleted_on: Side
    """Where the person deleted the file; its other copy goes to a SyncForge trash."""


@dataclass(frozen=True, slots=True)
class DeletionProposal:
    folder: str
    policy: SetPolicy
    deletions: tuple[Deletion, ...]
    to_drive: int
    """Other changes the same pass carries out: files copied to the drive..."""
    to_computer: int
    moved: int
    conflicts: int
    plan: MirrorPlan | SyncPlan


@dataclass(frozen=True, slots=True)
class Outcome:
    done: bool
    message: str
    """What happened, in English: the interface words it for the person."""
    renamed: RelativePath | None = None
    trashed: int = 0
    failed: int = 0


class NotPossible(SyncForgeError):
    """An action refused before anything was written."""


class Decisions:
    def __init__(
        self,
        catalog_path: Path,
        probe: VolumeProbe,
        *,
        pc_store: Path,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._catalog_path = catalog_path
        self._probe = probe
        self._pc_store = pc_store
        self._clock = clock

    @contextmanager
    def _db(self) -> Generator[sqlite3.Connection]:
        db = open_catalog(self._catalog_path, application_version=syncforge.__version__)
        try:
            yield db
        finally:
            db.close()

    def _drives(
        self, db: sqlite3.Connection
    ) -> dict[VolumeId, tuple[ProbedVolume, Identification]]:
        found: dict[VolumeId, tuple[ProbedVolume, Identification]] = {}
        for probed, result in identify_connected(
            self._probe, SqliteVolumeRegistry(db).known_volumes()
        ):
            if result.writes_allowed and result.volume_id is not None:
                found[result.volume_id] = (probed, result)
        return found

    def _writable(
        self, db: sqlite3.Connection, volume_id: VolumeId, label: str
    ) -> tuple[ProbedVolume, Identification]:
        found = self._drives(db).get(volume_id)
        if found is None:
            raise NotPossible(f"The drive {label!r} is not connected or not recognised.")
        probed, _ = found
        if not may_hold_copies(probed) or probed.read_only:
            raise NotPossible(
                f"The drive {label!r} cannot be written (not removable or read-only)."
            )
        return found

    @staticmethod
    def _label(db: sqlite3.Connection, volume_id: VolumeId) -> str:
        record = SqliteVolumeRegistry(db).get(volume_id)
        return "?" if record is None else record.label

    # ----- Conflicts ------------------------------------------------------------------

    def conflicts(self) -> list[ConflictView]:
        """Every open conflict. Reads only."""
        with self._db() as db:
            drives = self._drives(db)
            sync = SqliteSyncCatalog(db)
            views: list[ConflictView] = []
            stopped = SqliteFollowing(db).stopped()
            for pair in sync.list_pairs():
                if pair.id in stopped:
                    continue
                here = drives.get(pair.volume_id)
                for path in sorted(sync.open_conflicts(pair.id), key=str):
                    drive_state = None
                    if here is not None:
                        drive_state = _state(
                            Path(here[0].mount_point, *pair.key_root.parts, *path.parts)
                        )
                    views.append(
                        ConflictView(
                            folder=pair.name,
                            path=path,
                            drive_label=self._label(db, pair.volume_id),
                            drive_connected=here is not None,
                            computer=_state(Path(pair.pc_root, *path.parts)),
                            drive=drive_state,
                        )
                    )
            return views

    def copy_for_viewing(self, folder: str, path: RelativePath, side: Side, into: Path) -> Path:
        """Copy one version of a conflicting file to ``into`` to open it there.

        The original is only read: an application that opens the copy cannot change it.
        """
        with self._db() as db:
            pair = self._pair(db, folder)
            if side is Side.COMPUTER:
                source = Path(pair.pc_root, *path.parts)
            else:
                found = self._drives(db).get(pair.volume_id)
                if found is None:
                    raise NotPossible("The drive is not connected or not recognised.")
                source = Path(found[0].mount_point, *pair.key_root.parts, *path.parts)
        if not source.is_file():
            raise NotPossible(f"The file is not there any more: {source}")
        into.mkdir(parents=True, exist_ok=True)
        stem, suffix = Path(path.name).stem, Path(path.name).suffix
        where = "PC" if side is Side.COMPUTER else "cle"
        target = into / f"{stem} ({where}){suffix}"
        shutil.copyfile(source, target)
        target.chmod(0o444)
        return target

    def resolve(self, folder: str, path: RelativePath, choice: ConflictChoice) -> Outcome:
        with self._db() as db:
            pair = self._pair(db, folder)
            probed, result = self._writable(db, pair.volume_id, self._label(db, pair.volume_id))
            engine = TwoWaySync(SqliteSyncCatalog(db), clock=self._clock)
            self._pc_store.mkdir(parents=True, exist_ok=True)
            renamed = engine.resolve(
                pair,
                path,
                choice,
                pc=LocalVolumeAdapter(Path(pair.pc_root), new_volume_id(), label=folder),
                key=adapter_for(probed),
                pc_store=LocalVolumeAdapter(self._pc_store, new_volume_id(), label="SyncForge"),
                identification=result,
            )
            problem = refresh_recovery_files(db, probed, pair.volume_id, self._clock())
            SqliteDecisionLog(db).record(
                DecisionKind.CONFLICT, folder, at=self._clock(), detail=f"{path}\t{choice}"
            )
        message = f"Conflict on {path} resolved."
        if problem is not None:
            message += f" Recovery files not updated: {problem}"
        return Outcome(True, message, renamed=renamed)

    # ----- Deletions --------------------------------------------------------------------

    def folders(self) -> list[FolderView]:
        """Mirrors and two-way folders, the only ones that may propagate a deletion."""
        with self._db() as db:
            drives = self._drives(db)
            stopped = SqliteFollowing(db).stopped()
            views = [
                FolderView(
                    s.name,
                    s.policy,
                    self._label(db, s.destination_volume_id),
                    s.destination_volume_id in drives,
                )
                for s in SqliteBackupCatalog(db).list_sets()
                if s.policy is SetPolicy.MIRROR and s.id not in stopped
            ]
            views += [
                FolderView(
                    p.name, SetPolicy.TWO_WAY, self._label(db, p.volume_id), p.volume_id in drives
                )
                for p in SqliteSyncCatalog(db).list_pairs()
                if p.id not in stopped
            ]
        return sorted(views, key=lambda v: v.name.casefold())

    def find_deletions(self, folder: str) -> DeletionProposal:
        """Compare both sides now. Reads only (files are read to compare their content)."""
        with self._db() as db:
            backup_set = SqliteBackupCatalog(db).find_set(folder)
            if backup_set is not None and backup_set.policy is SetPolicy.MIRROR:
                _followed(db, backup_set.id, folder)
                self._writable(db, backup_set.destination_volume_id, folder)
                rules = SqliteExclusions(db).rules(backup_set.id)
                source = ExcludingFolder(
                    Path(backup_set.source_root), new_volume_id(), label=folder, rules=rules
                )
                tracked = SqliteBackupCatalog(db).tracked_files(backup_set.id)
                plan = plan_mirror(source, without_excluded(tracked, rules))
                return DeletionProposal(
                    folder,
                    SetPolicy.MIRROR,
                    tuple(Deletion(p, Side.COMPUTER) for p in plan.deletions),
                    to_drive=len(plan.new) + len(plan.modified),
                    to_computer=0,
                    moved=len(plan.moves),
                    conflicts=0,
                    plan=plan,
                )
            pair = self._pair(db, folder)
            probed, _ = self._writable(db, pair.volume_id, folder)
            sync_plan = TwoWaySync(SqliteSyncCatalog(db), clock=self._clock).plan(
                pair,
                LocalVolumeAdapter(Path(pair.pc_root), new_volume_id(), label=folder),
                adapter_for(probed),
            )
        deletions = tuple(
            Deletion(item.path, Side.COMPUTER if item.action is A.DELETE_ON_KEY else Side.DRIVE)
            for item in sync_plan.of(A.DELETE_ON_KEY, A.DELETE_ON_PC)
        )
        return DeletionProposal(
            folder,
            SetPolicy.TWO_WAY,
            deletions,
            to_drive=len(sync_plan.of(A.TO_KEY, A.REPAIR_KEY)),
            to_computer=len(sync_plan.of(A.TO_PC)),
            moved=len(sync_plan.of(A.MOVE_ON_KEY, A.MOVE_ON_PC)),
            conflicts=len(sync_plan.of(A.CONFLICT)),
            plan=sync_plan,
        )

    def apply(self, proposal: DeletionProposal, chosen: Sequence[RelativePath]) -> Outcome:
        """Run the folder's pass, sending only the ``chosen`` deletions to a trash.

        The other deletions are kept and proposed again next time.
        """
        wanted = set(chosen)
        unknown = wanted - {d.path for d in proposal.deletions}
        if unknown:
            raise NotPossible("Only proposed deletions can be confirmed.")
        with self._db() as db:
            if isinstance(proposal.plan, MirrorPlan):
                backup_set = self._set(db, proposal.folder)
                outcome = self._apply_mirror(db, backup_set, proposal.plan, wanted)
            else:
                pair = self._pair(db, proposal.folder)
                outcome = self._apply_sync(db, pair, proposal.plan, wanted)
            SqliteDecisionLog(db).record(
                DecisionKind.DELETIONS,
                proposal.folder,
                at=self._clock(),
                detail=f"{len(wanted)}/{len(proposal.deletions)}",
            )
            return outcome

    def _apply_mirror(
        self,
        db: sqlite3.Connection,
        backup_set: BackupSet,
        plan: MirrorPlan,
        wanted: set[RelativePath],
    ) -> Outcome:
        probed, result = self._writable(db, backup_set.destination_volume_id, backup_set.name)
        engine = BackupEngine(
            SqliteBackupCatalog(db), clock=self._clock, file_system_name=probed.hints.file_system
        )
        report = engine.run(
            backup_set,
            ExcludingFolder(
                Path(backup_set.source_root),
                new_volume_id(),
                label=backup_set.name,
                rules=SqliteExclusions(db).rules(backup_set.id),
            ),
            adapter_for(probed),
            result,
            moves=plan.moves,
            trash=[p for p in plan.deletions if p in wanted],
        )
        problem = refresh_recovery_files(
            db, probed, backup_set.destination_volume_id, self._clock()
        )
        trashed = sum(1 for item in report.items if item.status == "trashed")
        failed = sum(1 for item in report.items if item.status == "error")
        message = f"Mirror {report.status}. {report.note or ''}".strip()
        if problem is not None:
            message += f" Recovery files not updated: {problem}"
        return Outcome(report.status == "completed", message, trashed=trashed, failed=failed)

    def _apply_sync(
        self, db: sqlite3.Connection, pair: SyncPair, plan: SyncPlan, wanted: set[RelativePath]
    ) -> Outcome:
        probed, result = self._writable(db, pair.volume_id, pair.name)
        kept = SyncPlan(
            tuple(
                item
                for item in plan.items
                if item.action not in (A.DELETE_ON_KEY, A.DELETE_ON_PC) or item.path in wanted
            ),
            plan.unreadable,
        )
        self._pc_store.mkdir(parents=True, exist_ok=True)
        report = TwoWaySync(SqliteSyncCatalog(db), clock=self._clock).run(
            pair,
            kept,
            pc=LocalVolumeAdapter(Path(pair.pc_root), new_volume_id(), label=pair.name),
            key=adapter_for(probed),
            pc_store=LocalVolumeAdapter(self._pc_store, new_volume_id(), label="SyncForge"),
            identification=result,
            apply_deletions=True,
        )
        problem = refresh_recovery_files(db, probed, pair.volume_id, self._clock())
        trashed = report.count(A.DELETE_ON_KEY) + report.count(A.DELETE_ON_PC)
        message = "Synchronisation completed." if not report.failed else "Synchronisation partial."
        if problem is not None:
            message += f" Recovery files not updated: {problem}"
        return Outcome(not report.failed, message, trashed=trashed, failed=len(report.failed))

    # ----- Lookups ------------------------------------------------------------------------

    @staticmethod
    def _pair(db: sqlite3.Connection, name: str) -> SyncPair:
        pair = SqliteSyncCatalog(db).find_pair(name)
        if pair is None:
            raise NotPossible(f"No synchronisation named {name!r}.")
        _followed(db, pair.id, name)
        return pair

    @staticmethod
    def _set(db: sqlite3.Connection, name: str) -> BackupSet:
        backup_set = SqliteBackupCatalog(db).find_set(name)
        if backup_set is None or backup_set.policy is not SetPolicy.MIRROR:
            raise NotPossible(f"No mirror named {name!r}.")
        _followed(db, backup_set.id, name)
        return backup_set


def _followed(db: sqlite3.Connection, protection_id: UUID, name: str) -> None:
    if SqliteFollowing(db).is_stopped(protection_id):
        raise NotPossible(f"{name!r} is no longer followed: resume it from the Accueil page.")


def _state(path: Path) -> FileState | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    if not path.is_file():
        return None
    return FileState(stat.st_size, datetime.fromtimestamp(stat.st_mtime, UTC))
