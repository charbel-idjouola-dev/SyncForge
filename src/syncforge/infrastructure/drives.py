"""Gather what the Supports page shows: catalog, connected drives, retention. Reads only."""

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from syncforge.application.drives import (
    Connection,
    DriveDetail,
    DriveRecord,
    DrivesView,
    FolderOnDrive,
    LastCheck,
    OtherDrive,
    describe_drive,
)
from syncforge.application.errors import SyncForgeError
from syncforge.application.ports.volumes import ProbedVolume, VolumeProbe
from syncforge.domain.enums import ScheduleKind, SetPolicy
from syncforge.domain.identifiers import VolumeId
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import from_micros
from syncforge.infrastructure.catalog.integrity import SqliteIntegrityCatalog
from syncforge.infrastructure.catalog.retention import SqliteRetentionCatalog
from syncforge.infrastructure.catalog.retention_settings import load_policy
from syncforge.infrastructure.catalog.schedules import SqliteScheduleCatalog
from syncforge.infrastructure.catalog.sync import SqliteSyncCatalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.platform.common.connected import adapter_for, identify_connected


@dataclass(frozen=True, slots=True)
class Present:
    """A drive of the catalog connected right now."""

    probed: ProbedVolume
    certain: bool
    free_bytes: int | None


def connected_drives(
    registry: SqliteVolumeRegistry, probe: VolumeProbe
) -> tuple[dict[VolumeId, Present], list[ProbedVolume]]:
    """Drives of the catalog that are connected, and the other connected drives.

    A drive whose identity is not certain is reported as such and never as recognised.
    """
    mine: dict[VolumeId, Present] = {}
    others: list[ProbedVolume] = []
    for probed, result in identify_connected(probe, registry.known_volumes()):
        candidate = result.volume_id
        if candidate is None and len(result.candidates) == 1:
            candidate = result.candidates[0]
        if candidate is None:
            others.append(probed)
            continue
        certain = result.writes_allowed and result.volume_id is not None
        if candidate in mine and mine[candidate].certain and not certain:
            continue
        try:
            free = adapter_for(probed).free_bytes
        except SyncForgeError:
            free = None
        mine[candidate] = Present(probed, certain, free)
    return mine, others


def last_check(db: sqlite3.Connection, volume_id: VolumeId) -> LastCheck | None:
    row = db.execute(
        "SELECT finished_at, verified, damaged, missing FROM verifications"
        " WHERE volume_id = ? ORDER BY finished_at DESC, id DESC LIMIT 1",
        (str(volume_id),),
    ).fetchone()
    if row is None:
        return None
    return LastCheck(from_micros(int(row[0])), int(row[1]), int(row[2]), int(row[3]))


def load_drives(db: sqlite3.Connection, probe: VolumeProbe, now: datetime) -> DrivesView:
    """The Supports page. Never writes on a drive nor in the catalog."""
    registry = SqliteVolumeRegistry(db)
    mine, others = connected_drives(registry, probe)
    schedules = SqliteScheduleCatalog(db).all()
    integrity = SqliteIntegrityCatalog(db)
    retention = SqliteRetentionCatalog(db)
    sync = SqliteSyncCatalog(db)
    sets = SqliteBackupCatalog(db).list_sets()
    pairs = sync.list_pairs()
    policy = load_policy(db)
    details: list[DriveDetail] = []
    for record in registry.all_records():
        volume_id = record.volume_id
        here = mine.get(volume_id)
        if here is None:
            connection, mount, file_system = Connection.AWAY, None, None
            capacity, free = record.recorded_hints.capacity_bytes, None
        else:
            connection = Connection.RECOGNISED if here.certain else Connection.UNCERTAIN
            mount, file_system = here.probed.mount_point, here.probed.hints.file_system
            capacity, free = here.probed.hints.capacity_bytes, here.free_bytes
        check_task = next(
            (s for s in schedules if s.kind is ScheduleKind.VERIFY and s.volume_id == volume_id),
            None,
        )
        drive = DriveRecord(
            volume_id=volume_id,
            label=record.label,
            connection=connection,
            mount_point=mount,
            file_system=file_system or record.recorded_hints.file_system,
            capacity_bytes=capacity,
            free_bytes=free,
            enrolled_at=record.enrolled_at,
            last_seen_at=record.last_seen_at,
            last_check=last_check(db, volume_id),
            check_every=None if check_task is None else check_task.period,
            problems=tuple(integrity.problems(volume_id)),
        )
        folders = [
            FolderOnDrive(s.name, s.policy, s.destination_root)
            for s in sets
            if s.destination_volume_id == volume_id
        ] + [
            FolderOnDrive(p.name, SetPolicy.TWO_WAY, p.key_root)
            for p in pairs
            if p.volume_id == volume_id
        ]
        versions = [*retention.stored_versions(volume_id), *sync.retention_copies(volume_id)]
        details.append(describe_drive(drive, folders, versions, now=now, policy=policy))
    details.sort(key=lambda d: (d.record.connection is Connection.AWAY, d.record.label.casefold()))
    return DrivesView(
        tuple(details),
        tuple(OtherDrive(p.mount_point, p.label, p.hints.capacity_bytes) for p in others),
    )
