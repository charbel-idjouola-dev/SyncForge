"""Copy a followed folder now, stop following it, resume it (milestone 09 g).

The same rules as the lab: SyncForge writes only on the protection's own drive,
removable, writable and recognised with certainty; the folder of the computer is
only read (a two-way synchronisation also copies from the drive to it, as the lab
does); deletions are never applied, they wait in the Decisions page. A stopped
protection is never copied; its copies and its history stay on the drive.
"""

import sqlite3
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import syncforge
from syncforge.application.first_run import Progress, StopRequest
from syncforge.application.ports.volumes import DriveType, ProbedVolume, VolumeProbe
from syncforge.application.protections import RunOutcome
from syncforge.domain.enums import BackupItemStatus, SetPolicy, SyncAction
from syncforge.domain.identifiers import VolumeId, new_volume_id
from syncforge.domain.paths import RelativePath
from syncforge.domain.volumes import Identification
from syncforge.engines.backup import BackupEngine
from syncforge.engines.mirror import plan_mirror
from syncforge.engines.two_way import TwoWaySync
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import open_catalog
from syncforge.infrastructure.catalog.following import SqliteFollowing
from syncforge.infrastructure.catalog.sync import SqliteSyncCatalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.first_run import CountedFolder, NotPossible
from syncforge.infrastructure.platform.common.connected import (
    adapter_for,
    identify_connected,
    refresh_recovery_files,
)
from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter


@dataclass(frozen=True, slots=True)
class _Found:
    id: UUID
    kind: str
    """``set`` (backup or mirror) or ``pair`` (two-way)."""
    policy: SetPolicy
    source: Path
    volume_id: VolumeId


class Protections:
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

    @staticmethod
    def _find(db: sqlite3.Connection, name: str) -> _Found:
        backup_set = SqliteBackupCatalog(db).find_set(name)
        if backup_set is not None:
            return _Found(
                backup_set.id,
                "set",
                backup_set.policy,
                Path(backup_set.source_root),
                backup_set.destination_volume_id,
            )
        pair = SqliteSyncCatalog(db).find_pair(name)
        if pair is not None:
            return _Found(pair.id, "pair", SetPolicy.TWO_WAY, Path(pair.pc_root), pair.volume_id)
        raise NotPossible(f"« {name} » n'est pas suivi par SyncForge.")

    # ----- Stop and resume ----------------------------------------------------------------

    def stop_following(self, name: str) -> None:
        """Nothing is erased: the copies stay on the drive, restorable."""
        with self._db() as db:
            found = self._find(db, name)
            SqliteFollowing(db).stop(found.id, found.kind, at=self._clock())

    def resume(self, name: str) -> None:
        with self._db() as db:
            SqliteFollowing(db).resume(self._find(db, name).id)

    # ----- Copy now -------------------------------------------------------------------------

    def _drive(
        self, db: sqlite3.Connection, volume_id: VolumeId
    ) -> tuple[ProbedVolume, Identification]:
        known = SqliteVolumeRegistry(db).known_volumes()
        for probed, result in identify_connected(self._probe, known):
            if result.volume_id != volume_id:
                continue
            if probed.drive_type is not DriveType.REMOVABLE or probed.read_only:
                raise NotPossible("SyncForge ne peut pas écrire sur cette clé.")
            if not result.writes_allowed:
                raise NotPossible("La clé n'est pas reconnue avec certitude.")
            return probed, result
        raise NotPossible("La clé de ce dossier n'est pas branchée.")

    def run_now(self, name: str, progress: Progress, stop: StopRequest) -> RunOutcome:
        with self._db() as db:
            found = self._find(db, name)
            if SqliteFollowing(db).is_stopped(found.id):
                raise NotPossible(f"« {name} » n'est plus suivi : reprenez-le d'abord.")
            if not found.source.is_dir():
                raise NotPossible(f"Le dossier {found.source} n'existe plus sur l'ordinateur.")
            probed, result = self._drive(db, found.volume_id)
            if found.source.resolve().is_relative_to(Path(probed.mount_point).resolve()):
                raise NotPossible("Le dossier est sur la clé elle-même.")
            if found.kind == "pair":
                outcome = self._sync(db, name, probed, result, progress, stop)
            else:
                outcome = self._backup(db, name, probed, result, progress, stop)
            problem = refresh_recovery_files(db, probed, found.volume_id, self._clock())
        return RunOutcome(
            name=outcome.name,
            policy=outcome.policy,
            status=outcome.status,
            copied=outcome.copied,
            bytes_copied=outcome.bytes_copied,
            failed=outcome.failed,
            note=outcome.note,
            recovery_problem=problem,
            to_computer=outcome.to_computer,
            deletions_waiting=outcome.deletions_waiting,
            deleted=outcome.deleted,
            conflicts_waiting=outcome.conflicts_waiting,
        )

    def _backup(
        self,
        db: sqlite3.Connection,
        name: str,
        probed: ProbedVolume,
        result: Identification,
        progress: Progress,
        stop: StopRequest,
    ) -> RunOutcome:
        catalog = SqliteBackupCatalog(db)
        backup_set = catalog.find_set(name)
        assert backup_set is not None
        source_root = Path(backup_set.source_root)
        source = CountedFolder(source_root, label=source_root.name, progress=progress, side="pc")
        moves: tuple[tuple[RelativePath, RelativePath], ...] = ()
        deleted: tuple[str, ...] = ()
        if backup_set.policy is SetPolicy.MIRROR:
            plan = plan_mirror(source, catalog.tracked_files(backup_set.id))
            moves = tuple(plan.moves)
            deleted = tuple(str(path) for path in plan.deletions)
        report = BackupEngine(
            catalog,
            clock=self._clock,
            file_system_name=probed.hints.file_system,
            cancellation=stop,
        ).run(
            backup_set,
            source,
            adapter_for(probed),
            result,
            moves=moves,
            trash=(),
        )
        failed = tuple(
            str(i.path)
            for i in report.items
            if i.status in (BackupItemStatus.ERROR, BackupItemStatus.UNSTABLE)
        )
        return RunOutcome(
            name=name,
            policy=backup_set.policy,
            status=str(report.status),
            copied=report.count(BackupItemStatus.COPIED),
            bytes_copied=report.bytes_copied,
            failed=failed,
            note=report.note,
            recovery_problem=None,
            deletions_waiting=len(deleted),
            deleted=deleted,
        )

    def _sync(
        self,
        db: sqlite3.Connection,
        name: str,
        probed: ProbedVolume,
        result: Identification,
        progress: Progress,
        stop: StopRequest,
    ) -> RunOutcome:
        catalog = SqliteSyncCatalog(db)
        pair = catalog.find_pair(name)
        assert pair is not None
        folder = Path(pair.pc_root)
        engine = TwoWaySync(catalog, clock=self._clock, cancellation=stop)
        plan = engine.plan(
            pair, LocalVolumeAdapter(folder, new_volume_id(), label=name), adapter_for(probed)
        )
        self._pc_store.mkdir(parents=True, exist_ok=True)
        report = engine.run(
            pair,
            plan,
            pc=CountedFolder(folder, label=name, progress=progress, side="pc"),
            key=CountedFolder(Path(probed.mount_point), label=name, progress=progress, side="key"),
            pc_store=LocalVolumeAdapter(self._pc_store, new_volume_id(), label="SyncForge"),
            identification=result,
            apply_deletions=False,
        )
        if report.cancelled:
            status = "cancelled"
        elif report.failed:
            status = "partial"
        else:
            status = "completed"
        deletions = plan.of(SyncAction.DELETE_ON_KEY, SyncAction.DELETE_ON_PC)
        return RunOutcome(
            name=name,
            policy=SetPolicy.TWO_WAY,
            status=status,
            copied=report.count(SyncAction.TO_KEY),
            bytes_copied=report.bytes_copied,
            failed=tuple(str(i.path) for i in report.failed),
            note=None,
            recovery_problem=None,
            to_computer=report.count(SyncAction.TO_PC),
            deletions_waiting=len(deletions),
            deleted=tuple(str(item.path) for item in deletions),
            conflicts_waiting=len(catalog.open_conflicts(pair.id)),
        )
