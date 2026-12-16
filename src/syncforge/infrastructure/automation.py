"""The Réglages page: automatic copies, frequency per folder, retention, start (09 k).

Switching the automatic copies on registers the automatic pass in the Task Scheduler
(SyncForge does it itself since D09-e) and gives a frequency to whatever had none:
folders once a day, drives checked once a week (D09-f); what was already set stays.
Switching off removes the task; the frequencies are kept for when it comes back.
Changing the retention rules deletes nothing: "Nettoyer…" shows what they allow.
"""

import sqlite3
from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import syncforge
from syncforge.application.automation import (
    DEFAULT_CHECK,
    DEFAULT_FREQUENCY,
    AutomationView,
    Defaults,
    FolderFrequency,
)
from syncforge.application.ports.automation import StartupEntry, TaskScheduler
from syncforge.application.reports import DecisionKind, every_text, policy_text
from syncforge.domain.enums import ScheduleKind, SetPolicy
from syncforge.domain.retention import RetentionPolicy
from syncforge.domain.schedules import Schedule
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import open_catalog
from syncforge.infrastructure.catalog.decision_log import SqliteDecisionLog
from syncforge.infrastructure.catalog.following import SqliteFollowing
from syncforge.infrastructure.catalog.retention_settings import load_policy, save_policy
from syncforge.infrastructure.catalog.schedules import SqliteScheduleCatalog
from syncforge.infrastructure.catalog.sync import SqliteSyncCatalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.first_run import NotPossible


class Automation:
    def __init__(
        self,
        catalog_path: Path,
        scheduler: TaskScheduler,
        startup: StartupEntry,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._catalog_path = catalog_path
        self._scheduler = scheduler
        self._startup = startup
        self._clock = clock

    @contextmanager
    def _db(self) -> Generator[sqlite3.Connection]:
        db = open_catalog(self._catalog_path, application_version=syncforge.__version__)
        try:
            yield db
        finally:
            db.close()

    @staticmethod
    def _task(schedules: list[Schedule], kind: ScheduleKind, owner: object) -> Schedule | None:
        for task in schedules:
            if task.kind is kind and owner in (task.set_id, task.pair_id):
                return task
        return None

    def view(self) -> AutomationView:
        with self._db() as db:
            schedules = SqliteScheduleCatalog(db).all()
            stopped = SqliteFollowing(db).stopped()
            folders: list[FolderFrequency] = []
            for backup_set in SqliteBackupCatalog(db).list_sets():
                task = self._task(schedules, ScheduleKind.BACKUP, backup_set.id)
                folders.append(
                    FolderFrequency(
                        backup_set.name,
                        backup_set.policy,
                        None if task is None else task.period,
                        backup_set.id in stopped,
                    )
                )
            for pair in SqliteSyncCatalog(db).list_pairs():
                task = self._task(schedules, ScheduleKind.SYNC, pair.id)
                folders.append(
                    FolderFrequency(
                        pair.name,
                        SetPolicy.TWO_WAY,
                        None if task is None else task.period,
                        pair.id in stopped,
                    )
                )
            policy = load_policy(db)
        folders.sort(key=lambda f: f.name.casefold())
        return AutomationView(
            scheduler_available=self._scheduler.available,
            task_present=self._scheduler.available and self._scheduler.present(),
            startup_available=self._startup.available,
            startup_on=self._startup.available and self._startup.enabled(),
            folders=tuple(folders),
            policy=policy,
        )

    # ----- Automatic copies -------------------------------------------------------------

    def defaults(self) -> Defaults:
        """What switching on would set. Nothing is changed."""
        with self._db() as db:
            schedules = SqliteScheduleCatalog(db).all()
            folders = [
                s.name
                for s in SqliteBackupCatalog(db).list_sets()
                if self._task(schedules, ScheduleKind.BACKUP, s.id) is None
            ] + [
                p.name
                for p in SqliteSyncCatalog(db).list_pairs()
                if self._task(schedules, ScheduleKind.SYNC, p.id) is None
            ]
            checked = {s.volume_id for s in schedules if s.kind is ScheduleKind.VERIFY}
            drives = [
                r.label
                for r in SqliteVolumeRegistry(db).all_records()
                if r.volume_id not in checked
            ]
        return Defaults(tuple(sorted(folders, key=str.casefold)), tuple(drives))

    def switch_on(self) -> Defaults:
        if not self._scheduler.available:
            raise NotPossible("Les copies automatiques demandent Windows.")
        self._scheduler.create()
        now = self._clock()
        with self._db() as db:
            catalog = SqliteScheduleCatalog(db)
            schedules = catalog.all()
            folders: list[str] = []
            for backup_set in SqliteBackupCatalog(db).list_sets():
                if self._task(schedules, ScheduleKind.BACKUP, backup_set.id) is None:
                    catalog.add(
                        ScheduleKind.BACKUP,
                        volume_id=backup_set.destination_volume_id,
                        set_id=backup_set.id,
                        period=DEFAULT_FREQUENCY,
                        at=now,
                    )
                    folders.append(backup_set.name)
            for pair in SqliteSyncCatalog(db).list_pairs():
                if self._task(schedules, ScheduleKind.SYNC, pair.id) is None:
                    catalog.add(
                        ScheduleKind.SYNC,
                        volume_id=pair.volume_id,
                        pair_id=pair.id,
                        period=DEFAULT_FREQUENCY,
                        at=now,
                    )
                    folders.append(pair.name)
            checked = {s.volume_id for s in schedules if s.kind is ScheduleKind.VERIFY}
            drives: list[str] = []
            for record in SqliteVolumeRegistry(db).all_records():
                if record.volume_id not in checked:
                    catalog.add(
                        ScheduleKind.VERIFY,
                        volume_id=record.volume_id,
                        period=DEFAULT_CHECK,
                        at=now,
                    )
                    drives.append(record.label)
            SqliteDecisionLog(db).record(DecisionKind.AUTOMATIC_ON, "SyncForge", at=now)
        return Defaults(tuple(sorted(folders, key=str.casefold)), tuple(drives))

    def switch_off(self) -> None:
        """The task goes; the frequencies stay, for when it comes back."""
        if self._scheduler.available:
            self._scheduler.remove()
            with self._db() as db:
                SqliteDecisionLog(db).record(
                    DecisionKind.AUTOMATIC_OFF, "SyncForge", at=self._clock()
                )

    # ----- Frequency of one folder ----------------------------------------------------

    def set_frequency(self, name: str, every: timedelta | None) -> None:
        with self._db() as db:
            catalog = SqliteScheduleCatalog(db)
            backup_set = SqliteBackupCatalog(db).find_set(name)
            pair = None if backup_set is not None else SqliteSyncCatalog(db).find_pair(name)
            if backup_set is None and pair is None:
                raise NotPossible(f"« {name} » n'est pas suivi par SyncForge.")
            kind = ScheduleKind.BACKUP if backup_set is not None else ScheduleKind.SYNC
            owner = backup_set.id if backup_set is not None else pair.id  # type: ignore[union-attr]
            task = self._task(catalog.all(), kind, owner)
            SqliteDecisionLog(db).record(
                DecisionKind.FREQUENCY, name, at=self._clock(), detail=every_text(every)
            )
            if every is None:
                if task is not None:
                    catalog.remove(task.id)
            elif task is not None:
                catalog.set_period(task.id, every)
            elif backup_set is not None:
                catalog.add(
                    kind,
                    volume_id=backup_set.destination_volume_id,
                    set_id=backup_set.id,
                    period=every,
                    at=self._clock(),
                )
            else:
                assert pair is not None
                catalog.add(
                    kind, volume_id=pair.volume_id, pair_id=pair.id, period=every, at=self._clock()
                )

    # ----- Retention and start ----------------------------------------------------------

    def set_policy(self, policy: RetentionPolicy) -> None:
        """For every drive. Nothing is deleted now."""
        with self._db() as db:
            save_policy(db, policy, at=self._clock())
            SqliteDecisionLog(db).record(
                DecisionKind.RETENTION,
                "toutes les clés",
                at=self._clock(),
                detail=policy_text(policy),
            )

    def set_startup(self, on: bool) -> None:
        if not self._startup.available:
            raise NotPossible("Le démarrage avec Windows demande Windows.")
        if on:
            self._startup.enable()
        else:
            self._startup.disable()
        with self._db() as db:
            SqliteDecisionLog(db).record(
                DecisionKind.STARTUP, "SyncForge", at=self._clock(), detail="on" if on else "off"
            )
