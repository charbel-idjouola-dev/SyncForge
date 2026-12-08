"""Gather the home screen's facts from the catalog and the connected drives. Reads only."""

import sqlite3
from datetime import datetime
from uuid import UUID

from syncforge.application.errors import SyncForgeError
from syncforge.application.overview import (
    DriveFacts,
    FolderFacts,
    Overview,
    ScheduleFacts,
    summarise,
)
from syncforge.application.ports.volumes import VolumeProbe
from syncforge.domain.enums import ScheduleKind, SetPolicy
from syncforge.domain.identifiers import VolumeId
from syncforge.domain.schedules import Schedule
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import from_micros
from syncforge.infrastructure.catalog.integrity import SqliteIntegrityCatalog
from syncforge.infrastructure.catalog.schedules import SqliteScheduleCatalog
from syncforge.infrastructure.catalog.sync import SqliteSyncCatalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.platform.common.connected import adapter_for, identify_connected


def _last_operation(db: sqlite3.Connection, set_id: str) -> tuple[datetime | None, str | None]:
    row = db.execute(
        "SELECT finished_at, status FROM operations WHERE kind = 'backup' AND set_id = ?"
        " AND finished_at IS NOT NULL ORDER BY finished_at DESC LIMIT 1",
        (set_id,),
    ).fetchone()
    if row is None:
        return None, None
    return from_micros(int(row[0])), str(row[1])


def _last_synced(db: sqlite3.Connection, pair_id: str) -> datetime | None:
    row = db.execute(
        "SELECT max(synced_at) FROM sync_base WHERE pair_id = ?", (pair_id,)
    ).fetchone()
    return None if row is None or row[0] is None else from_micros(int(row[0]))


def _damaged(db: sqlite3.Connection, volume_id: VolumeId) -> int:
    row = db.execute(
        "SELECT count(*) FROM stored_copies WHERE volume_id = ? AND status <> 'available'",
        (str(volume_id),),
    ).fetchone()
    return 0 if row is None else int(row[0])


def load_overview(db: sqlite3.Connection, probe: VolumeProbe, now: datetime) -> Overview:
    """What the home screen shows. Never writes on a drive nor in the catalog."""
    registry = SqliteVolumeRegistry(db)
    records = registry.all_records()
    labels = {record.volume_id: record.label for record in records}
    schedules = SqliteScheduleCatalog(db).all()

    def every(match: Schedule) -> bool:
        return match.kind is not ScheduleKind.VERIFY

    folders: list[FolderFacts] = []
    for backup_set in SqliteBackupCatalog(db).list_sets():
        done_at, result = _last_operation(db, str(backup_set.id))
        task = next((s for s in schedules if every(s) and s.set_id == backup_set.id), None)
        folders.append(
            FolderFacts(
                name=backup_set.name,
                policy=backup_set.policy,
                source=backup_set.source_root,
                drive_label=labels.get(backup_set.destination_volume_id, "?"),
                last_done_at=done_at,
                last_result=result,
                automatic_every=None if task is None else task.period,
            )
        )
    sync = SqliteSyncCatalog(db)
    for pair in sync.list_pairs():
        task = next((s for s in schedules if every(s) and s.pair_id == pair.id), None)
        folders.append(
            FolderFacts(
                name=pair.name,
                policy=SetPolicy.TWO_WAY,
                source=pair.pc_root,
                drive_label=labels.get(pair.volume_id, "?"),
                last_done_at=_last_synced(db, str(pair.id)),
                last_result=None if task is None else task.last_status,
                open_conflicts=len(sync.open_conflicts(pair.id)),
                automatic_every=None if task is None else task.period,
            )
        )
    folders.sort(key=lambda folder: folder.name.casefold())

    connected: dict[UUID, tuple[str, int | None, int | None, str | None]] = {}
    for probed, result in identify_connected(probe, registry.known_volumes()):
        if not result.writes_allowed or result.volume_id is None:
            continue
        try:
            free = adapter_for(probed).free_bytes
        except SyncForgeError:
            free = None
        connected[result.volume_id] = (
            probed.mount_point,
            probed.hints.capacity_bytes,
            free,
            probed.hints.file_system,
        )
    integrity = SqliteIntegrityCatalog(db)
    drives: list[DriveFacts] = []
    for record in records:
        here = connected.get(record.volume_id)
        drives.append(
            DriveFacts(
                label=record.label,
                mount_point=None if here is None else here[0],
                recognised=here is not None,
                capacity_bytes=record.recorded_hints.capacity_bytes if here is None else here[1],
                free_bytes=None if here is None else here[2],
                last_verified_at=integrity.last_verification(record.volume_id),
                damaged_copies=_damaged(db, record.volume_id),
                file_system=record.recorded_hints.file_system if here is None else here[3],
            )
        )
    return summarise(
        tuple(folders),
        tuple(drives),
        tuple(ScheduleFacts(s.last_run_at, s.period) for s in schedules),
        now,
    )
