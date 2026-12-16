"""Act on one drive from the Supports page (milestone 09 j, D09-d).

The same rules as the lab: SyncForge acts only on a drive recognised with
certainty. "Vérifier maintenant" only reads the copies (it rewrites the recovery
files of ``.syncforge/``, as every pass does); "Nettoyer" deletes only the old
versions the retention rules allow, after the owner saw the list, and judges them
again just before (D07.2): a current or protected version is never deleted (D03-b,
D03-c). A new name is kept in the catalog only: nothing is written on the drive.
"""

import sqlite3
from collections.abc import Callable, Collection, Generator
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import BinaryIO
from uuid import UUID

import syncforge
from syncforge.application.drives import (
    CheckOutcome,
    CleanupLine,
    CleanupOutcome,
    CleanupPreview,
    drive_name,
)
from syncforge.application.first_run import Progress, StopRequest
from syncforge.application.ports.sync import KeptCopy, SyncPair
from syncforge.application.ports.volumes import ProbedVolume, VolumeProbe
from syncforge.application.reports import DecisionKind, every_text
from syncforge.domain.enums import CopyCheck, ScheduleKind
from syncforge.domain.identifiers import SyncPairId, VolumeId, new_volume_id
from syncforge.domain.paths import RelativePath
from syncforge.domain.retention import CleanupPlan, StoredVersion, plan_cleanup
from syncforge.domain.volumes import Identification
from syncforge.engines.cleanup import CleanupEngine, CleanupReport
from syncforge.engines.integrity import IntegrityChecker
from syncforge.engines.two_way import TwoWaySync
from syncforge.infrastructure.catalog.database import open_catalog
from syncforge.infrastructure.catalog.decision_log import SqliteDecisionLog
from syncforge.infrastructure.catalog.integrity import SqliteIntegrityCatalog
from syncforge.infrastructure.catalog.retention import SqliteRetentionCatalog
from syncforge.infrastructure.catalog.retention_settings import load_policy
from syncforge.infrastructure.catalog.schedules import SqliteScheduleCatalog
from syncforge.infrastructure.catalog.sync import SqliteSyncCatalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.first_run import NotPossible
from syncforge.infrastructure.platform.common.connected import (
    adapter_for,
    identify_connected,
    refresh_recovery_files,
)
from syncforge.infrastructure.platform.common.external_drives import may_hold_copies
from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter


class _CountedDrive(LocalVolumeAdapter):
    """The drive, whose reads are counted to show the progress of a check."""

    def __init__(self, probed: ProbedVolume, progress: Progress) -> None:
        super().__init__(Path(probed.mount_point), new_volume_id(), label=probed.mount_point)
        self._progress = progress

    def open_read(self, path: RelativePath) -> AbstractContextManager[BinaryIO]:
        self._progress.saw(str(path))
        return super().open_read(path)


def old_versions(db: sqlite3.Connection, volume_id: VolumeId) -> list[StoredVersion]:
    """Every version on the drive the retention rules judge: backups and two-way copies."""
    return [
        *SqliteRetentionCatalog(db).stored_versions(volume_id),
        *SqliteSyncCatalog(db).retention_copies(volume_id),
    ]


def delete_old_versions(
    db: sqlite3.Connection,
    volume_id: VolumeId,
    plan: CleanupPlan,
    adapter: LocalVolumeAdapter,
    identification: Identification,
    *,
    now: datetime,
    clock: Callable[[], datetime],
) -> CleanupReport:
    """Delete the planned copies: the engine of backups, or the two-way one for its copies."""
    retention = SqliteRetentionCatalog(db)
    sync_catalog = SqliteSyncCatalog(db)
    kept_by_id: dict[UUID, tuple[SyncPair, KeptCopy]] = {
        kept.id: (pair, kept)
        for pair in sync_catalog.list_pairs()
        if pair.volume_id == volume_id
        for kept in sync_catalog.kept(pair.id)
    }
    backup_copies = tuple(c for c in plan.copies if c.copy_id not in kept_by_id)
    report = CleanupEngine(retention, clock=clock, policy=load_policy(db)).execute(
        CleanupPlan(backup_copies, plan.prunable_bytes, plan.target_bytes),
        volume_id,
        adapter,
        identification,
        now=now,
    )
    sync_engine = TwoWaySync(sync_catalog, clock=clock)
    by_pair: dict[SyncPairId, tuple[SyncPair, list[KeptCopy]]] = {}
    for copy in plan.copies:
        if copy.copy_id in kept_by_id:
            pair, kept = kept_by_id[copy.copy_id]
            by_pair.setdefault(pair.id, (pair, []))[1].append(kept)
    for pair, copies in by_pair.values():
        deleted, skipped = sync_engine.delete_kept(pair, copies, adapter)
        deleted_ids = {d.id for d in deleted}
        report.deleted.extend(c for c in plan.copies if c.copy_id in deleted_ids)
        for kept, reason in skipped:
            report.skipped.append((next(c for c in plan.copies if c.copy_id == kept.id), reason))
    return report


class DriveCare:
    def __init__(
        self,
        catalog_path: Path,
        probe: VolumeProbe,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._catalog_path = catalog_path
        self._probe = probe
        self._clock = clock

    @contextmanager
    def _db(self) -> Generator[sqlite3.Connection]:
        db = open_catalog(self._catalog_path, application_version=syncforge.__version__)
        try:
            yield db
        finally:
            db.close()

    @staticmethod
    def _label(db: sqlite3.Connection, volume_id: VolumeId) -> str:
        record = SqliteVolumeRegistry(db).get(volume_id)
        if record is None:
            raise NotPossible("Ce support n'est plus dans le catalogue.")
        return record.label

    def _drive(
        self, db: sqlite3.Connection, volume_id: VolumeId
    ) -> tuple[ProbedVolume, Identification]:
        known = SqliteVolumeRegistry(db).known_volumes()
        for probed, result in identify_connected(self._probe, known):
            if volume_id not in (result.volume_id, *result.candidates):
                continue
            if not result.writes_allowed or result.volume_id != volume_id:
                raise NotPossible(
                    "Ce support n'est pas reconnu avec certitude : SyncForge n'y touche pas."
                )
            return probed, result
        raise NotPossible("Ce support n'est pas branché.")

    def _refresh(
        self, db: sqlite3.Connection, probed: ProbedVolume, volume_id: VolumeId
    ) -> str | None:
        if not may_hold_copies(probed):
            return "SyncForge n'écrit pas sur ce type de disque : récupération pas mise à jour."
        if probed.read_only:
            return "le support est en lecture seule : fichiers de récupération pas mis à jour."
        return refresh_recovery_files(db, probed, volume_id, self._clock())

    # ----- Check now ------------------------------------------------------------------------

    def verify(self, volume_id: VolumeId, progress: Progress, stop: StopRequest) -> CheckOutcome:
        """Read back every copy and compare its SHA-256. Nothing on the drive is changed."""
        with self._db() as db:
            label = self._label(db, volume_id)
            probed, result = self._drive(db, volume_id)
            integrity = SqliteIntegrityCatalog(db)
            sync_catalog = SqliteSyncCatalog(db)
            pairs = [p for p in sync_catalog.list_pairs() if p.volume_id == volume_id]
            progress.total = len(integrity.copies_to_check(volume_id)) + sum(
                len(sync_catalog.base(p.id)) for p in pairs
            )
            drive = _CountedDrive(probed, progress)
            report = IntegrityChecker(integrity, clock=self._clock, cancellation=stop).check(
                volume_id, drive, result
            )
            damaged = [str(c.path) for c, check in report.results if check is CopyCheck.DAMAGED]
            missing = [str(c.path) for c, check in report.results if check is CopyCheck.MISSING]
            verified, edited = report.count(CopyCheck.VERIFIED), 0
            engine = TwoWaySync(sync_catalog, clock=self._clock, cancellation=stop)
            for pair in pairs:
                if stop.is_cancellation_requested:
                    break
                pair_check = engine.check_drive(pair, drive)
                verified += pair_check.verified
                damaged += [str(p) for p in pair_check.damaged]
                missing += [str(p) for p in pair_check.missing]
                edited += len(pair_check.edited)
            cancelled = stop.is_cancellation_requested
            if not cancelled:
                schedules = SqliteScheduleCatalog(db)
                for task in schedules.all():
                    if task.kind is ScheduleKind.VERIFY and task.volume_id == volume_id:
                        schedules.record_run(
                            task.id, at=self._clock(), status="completed", done=True
                        )
            problem = self._refresh(db, probed, volume_id)
        return CheckOutcome(
            label=label,
            verified=verified,
            damaged=tuple(damaged),
            missing=tuple(missing),
            edited=edited,
            bytes_read=report.bytes_read,
            cancelled=cancelled,
            recovery_problem=problem,
        )

    # ----- Automatic check ----------------------------------------------------------------

    def set_check_every(self, volume_id: VolumeId, period: timedelta | None) -> None:
        """``None``: never checked automatically. Works with the drive unplugged."""
        with self._db() as db:
            label = self._label(db, volume_id)
            SqliteDecisionLog(db).record(
                DecisionKind.CHECK_FREQUENCY, label, at=self._clock(), detail=every_text(period)
            )
            schedules = SqliteScheduleCatalog(db)
            tasks = [
                t
                for t in schedules.all()
                if t.kind is ScheduleKind.VERIFY and t.volume_id == volume_id
            ]
            if period is None:
                for task in tasks:
                    schedules.remove(task.id)
            elif tasks:
                schedules.set_period(tasks[0].id, period)
                for task in tasks[1:]:
                    schedules.remove(task.id)
            else:
                schedules.add(
                    ScheduleKind.VERIFY, volume_id=volume_id, period=period, at=self._clock()
                )

    # ----- Clean up ---------------------------------------------------------------------------

    def cleanup_preview(self, volume_id: VolumeId) -> CleanupPreview:
        """What the rules allow to delete today. Nothing is deleted."""
        with self._db() as db:
            label = self._label(db, volume_id)
            probed, _ = self._drive(db, volume_id)
            plan = plan_cleanup(
                old_versions(db, volume_id), now=self._clock(), policy=load_policy(db)
            )
            free = adapter_for(probed).free_bytes
        return CleanupPreview(
            label=label,
            lines=tuple(
                CleanupLine(c.copy_id, str(c.path), c.backed_up_at, c.size_bytes)
                for c in plan.copies
            ),
            free_bytes=free,
        )

    def cleanup(self, volume_id: VolumeId, chosen: Collection[UUID]) -> CleanupOutcome:
        """Delete the versions the owner saw, if the rules still allow it (judged again now)."""
        with self._db() as db:
            label = self._label(db, volume_id)
            probed, result = self._drive(db, volume_id)
            if not may_hold_copies(probed):
                raise NotPossible("SyncForge n'écrit pas sur ce type de disque.")
            if probed.read_only:
                raise NotPossible("Le support est en lecture seule : rien n'a été supprimé.")
            now = self._clock()
            versions = old_versions(db, volume_id)
            plan = plan_cleanup(versions, now=now, policy=load_policy(db))
            wanted = set(chosen)
            copies = tuple(c for c in plan.copies if c.copy_id in wanted)
            report = delete_old_versions(
                db,
                volume_id,
                CleanupPlan(copies, plan.prunable_bytes, None),
                adapter_for(probed),
                result,
                now=now,
                clock=self._clock,
            )
            allowed = {c.copy_id for c in copies}
            kept = [(str(c.path), reason) for c, reason in report.skipped]
            kept += [
                (str(c.path), "les règles la gardent désormais")
                for c in versions
                if c.copy_id in wanted - allowed
            ]
            problem = self._refresh(db, probed, volume_id)
            SqliteDecisionLog(db).record(
                DecisionKind.CLEANUP, label, at=now, detail=str(len(report.deleted))
            )
        return CleanupOutcome(
            label=label,
            deleted=len(report.deleted),
            freed_bytes=report.freed_bytes,
            kept=tuple(kept),
            unrecorded=tuple((str(c.path), reason) for c, reason in report.unrecorded),
            recovery_problem=problem,
        )

    # ----- Rename ---------------------------------------------------------------------------

    def rename(self, volume_id: VolumeId, text: str) -> str:
        """The name SyncForge shows; the drive and its identity do not change."""
        with self._db() as db:
            registry = SqliteVolumeRegistry(db)
            current = self._label(db, volume_id)
            others = [r.label for r in registry.all_records() if r.volume_id != volume_id]
            try:
                name = drive_name(text, others)
            except ValueError as error:
                raise NotPossible(str(error)) from error
            if name != current or registry.owner_name(volume_id) is None:
                registry.rename(volume_id, name, at=self._clock())
                SqliteDecisionLog(db).record(
                    DecisionKind.DRIVE_RENAMED, current, at=self._clock(), detail=name
                )
            return name
