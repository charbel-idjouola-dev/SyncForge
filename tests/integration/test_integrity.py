"""Integrity checks of a volume and their effect on later backups (D04.2)."""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from syncforge.application.errors import InvalidOperationError
from syncforge.domain.enums import (
    BackupItemStatus,
    CopyCheck,
    IdentificationVerdict,
    ScheduleKind,
)
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.paths import RelativePath, make_relative_path
from syncforge.domain.volumes import Identification, ManifestMissing, SystemHints, VolumeObservation
from syncforge.engines.backup import BackupEngine, BackupReport
from syncforge.engines.integrity import IntegrityChecker, IntegrityReport
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import open_catalog
from syncforge.infrastructure.catalog.integrity import SqliteIntegrityCatalog
from syncforge.infrastructure.catalog.recovery import SqliteRecoveryReader
from syncforge.infrastructure.catalog.schedules import SqliteScheduleCatalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.testing.fake_volume import FakeVolumeAdapter

pytestmark = pytest.mark.integration
T0 = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
ROOT = "SyncForge Backups/Docs"


def p(value: str) -> RelativePath:
    return make_relative_path(value)


class World:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db
        self.now = T0
        self.volume_id = new_volume_id()
        SqliteVolumeRegistry(db).enrol(
            self.volume_id, label="KEY", hints=SystemHints(), mount_point="D:\\", at=T0
        )
        self.backups = SqliteBackupCatalog(db)
        self.integrity = SqliteIntegrityCatalog(db)
        self.set = self.backups.create_set(
            "Docs",
            source_root="C:\\Docs",
            destination_volume_id=self.volume_id,
            destination_root=p(ROOT),
            at=T0,
        )
        self.pc = FakeVolumeAdapter(new_volume_id(), capacity_bytes=10**9)
        self.key = FakeVolumeAdapter(self.volume_id, capacity_bytes=10**9)
        self.verdict = IdentificationVerdict.RECOGNIZED

    def identification(self) -> Identification:
        observation = VolumeObservation("D:\\", "KEY", SystemHints(), ManifestMissing())
        return Identification(observation, self.verdict, self.volume_id, (), "test")

    def back_up(self) -> BackupReport:
        self.now += timedelta(minutes=1)
        return BackupEngine(self.backups, clock=lambda: self.now, free_space_reserve=0).run(
            self.set, self.pc, self.key, self.identification()
        )

    def check(self) -> IntegrityReport:
        return IntegrityChecker(self.integrity, clock=lambda: self.now).check(
            self.volume_id, self.key, self.identification()
        )


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    db = open_catalog(tmp_path / "catalog.sqlite3", application_version="0.8.0")
    w = World(db)
    w.pc.add_file(p("a.txt"), b"alpha")
    w.pc.add_file(p("b.txt"), b"beta")
    w.back_up()
    w.pc.add_file(p("a.txt"), b"alpha 2")
    w.back_up()
    yield w
    db.close()


def test_healthy_volume(world: World) -> None:
    report = world.check()
    assert report.healthy
    assert report.count(CopyCheck.VERIFIED) == 3
    assert world.integrity.problems(world.volume_id) == []
    assert world.integrity.last_verification(world.volume_id) == world.now


def test_damaged_copy_is_found_and_copied_again(world: World) -> None:
    world.key.add_file(p(f"{ROOT}/b.txt"), b"BETA")
    report = world.check()
    assert not report.healthy
    assert report.count(CopyCheck.DAMAGED) == 1
    assert world.integrity.problems(world.volume_id) == [(f"{ROOT}/b.txt", "suspect")]
    # the damaged copy no longer counts: the next backup copies the file again
    statuses = {str(i.path): i.status for i in world.back_up().items}
    assert statuses["b.txt"] is BackupItemStatus.COPIED
    with world.key.open_read(p(f"{ROOT}/b.txt")) as stream:
        assert stream.read() == b"beta"
    # the damaged file was set aside, not deleted, and is no longer followed
    versions = world.key.list_directory(p(f"{ROOT}/SyncForge Versions"))
    aside = [e.path for e in versions if e.path.name.startswith("b.syncforge-v")]
    assert len(aside) == 1
    with world.key.open_read(aside[0]) as stream:
        assert stream.read() == b"BETA"
    assert world.check().healthy
    assert world.integrity.problems(world.volume_id) == []
    copies = [c for f in SqliteRecoveryReader(world.db).read_set(world.set).files for c in f.copies]
    assert str(aside[0]) not in [str(c.copy_path) for c in copies]


def test_missing_copy_is_found_and_copied_again(world: World) -> None:
    world.key.remove_file(p(f"{ROOT}/b.txt"))
    report = world.check()
    assert report.count(CopyCheck.MISSING) == 1
    assert world.integrity.problems(world.volume_id) == [(f"{ROOT}/b.txt", "missing")]
    statuses = {str(i.path): i.status for i in world.back_up().items}
    assert statuses["b.txt"] is BackupItemStatus.COPIED
    assert world.check().healthy


def test_check_is_refused_on_an_unrecognised_drive(world: World) -> None:
    world.verdict = IdentificationVerdict.HINTS_MATCH
    with pytest.raises(InvalidOperationError):
        world.check()


def test_schedules_are_stored(world: World) -> None:
    schedules = SqliteScheduleCatalog(world.db)
    backup = schedules.add(
        ScheduleKind.BACKUP,
        volume_id=world.volume_id,
        set_id=world.set.id,
        period=timedelta(days=1),
        at=T0,
    )
    verify = schedules.add(
        ScheduleKind.VERIFY, volume_id=world.volume_id, period=timedelta(days=7), at=T0
    )
    assert [s.id for s in schedules.all()] == [backup.id, verify.id]
    assert backup.is_due(T0)
    schedules.record_run(backup.id, at=T0, status="failed", done=False)
    assert schedules.get(backup.id).is_due(T0 + timedelta(hours=1))
    assert schedules.get(backup.id).last_status == "failed"
    schedules.record_run(backup.id, at=T0, status="completed", done=True)
    assert not schedules.get(backup.id).is_due(T0 + timedelta(hours=23))
    schedules.remove(verify.id)
    assert [s.id for s in schedules.all()] == [backup.id]
