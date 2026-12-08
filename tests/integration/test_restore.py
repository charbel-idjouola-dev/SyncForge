"""Restore engine: plan, verified copy, protection of current files, journal (D08)."""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from syncforge.application.errors import (
    EntryNotFoundError,
    InsufficientSpaceError,
    InvalidOperationError,
)
from syncforge.domain.enums import (
    IdentificationVerdict,
    OperationStatus,
    RestoreAction,
    RestoreItemStatus,
)
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.paths import RelativePath, make_relative_path
from syncforge.domain.restores import RestorePlan, RestoreRequest
from syncforge.domain.volumes import Identification, ManifestMissing, SystemHints, VolumeObservation
from syncforge.engines.backup import BackupEngine
from syncforge.engines.restore import (
    PART_SUFFIX,
    RestoreEngine,
    RestoreReport,
    latest_requests,
    plan_restore,
)
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import open_catalog
from syncforge.infrastructure.catalog.restores import SqliteRestoreLog
from syncforge.infrastructure.catalog.retention import SqliteRetentionCatalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter
from syncforge.infrastructure.testing.fake_volume import FakeVolumeAdapter

pytestmark = pytest.mark.integration
A = RestoreAction
S = RestoreItemStatus
T0 = datetime(2026, 12, 8, 20, 0, tzinfo=UTC)
ROOT = "SyncForge Backups/Docs"


def p(value: str) -> RelativePath:
    return make_relative_path(value)


class Cancel:
    def __init__(self, after: int) -> None:
        self.left = after

    @property
    def is_cancellation_requested(self) -> bool:
        self.left -= 1
        return self.left < 0


class World:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.now = T0
        self.volume_id = new_volume_id()
        SqliteVolumeRegistry(db).enrol(
            self.volume_id, label="KEY", hints=SystemHints(), mount_point="D:\\", at=T0
        )
        self.backups = SqliteBackupCatalog(db)
        self.retention = SqliteRetentionCatalog(db)
        self.log = SqliteRestoreLog(db)
        self.set = self.backups.create_set(
            "Docs",
            source_root="C:\\Docs",
            destination_volume_id=self.volume_id,
            destination_root=p(ROOT),
            at=T0,
        )
        self.pc = FakeVolumeAdapter(new_volume_id(), capacity_bytes=10**9)
        self.key = FakeVolumeAdapter(self.volume_id, capacity_bytes=10**9)
        self.safe = FakeVolumeAdapter(new_volume_id(), capacity_bytes=10**9)

    def identification(self) -> Identification:
        observation = VolumeObservation("D:\\", "KEY", SystemHints(), ManifestMissing())
        return Identification(
            observation, IdentificationVerdict.RECOGNIZED, self.volume_id, (), "test"
        )

    def back_up(self, **files: bytes) -> None:
        for name, content in files.items():
            self.pc.add_file(p(name.replace("__", "/")), content)
        BackupEngine(self.backups, clock=lambda: self.now, free_space_reserve=0).run(
            self.set, self.pc, self.key, self.identification()
        )
        self.now += timedelta(minutes=1)

    def latest(self, under: str | None = None) -> list[RestoreRequest]:
        return latest_requests(
            self.backups.tracked_files(self.set.id),
            p(ROOT),
            under=None if under is None else p(under),
        )

    def plan(self, requests: list[RestoreRequest]) -> RestorePlan:
        return plan_restore(requests, self.key, self.pc, free_bytes=10**9, reserve_bytes=0)

    def restore(
        self, plan: RestorePlan, *, protection: bool = True, cancel_after: int | None = None
    ) -> RestoreReport:
        engine = RestoreEngine(
            self.log,
            clock=lambda: self.now,
            cancellation=None if cancel_after is None else Cancel(cancel_after),
        )
        return engine.run(
            plan,
            drive=self.key,
            drive_volume_id=self.volume_id,
            identification=self.identification(),
            target=self.pc,
            protection=self.safe if protection else None,
            set_id=self.set.id,
        )

    def read(self, fs: FakeVolumeAdapter, path: str) -> bytes:
        with fs.open_read(p(path)) as stream:
            return stream.read()


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    db = open_catalog(tmp_path / "catalog.sqlite3", application_version="0.7.0")
    yield World(db)
    db.close()


def exists(fs: FakeVolumeAdapter, path: str) -> bool:
    try:
        fs.stat(p(path))
    except EntryNotFoundError:
        return False
    return True


def actions(plan: RestorePlan) -> dict[str, RestoreAction]:
    return {str(i.request.target): i.action for i in plan.items}


def statuses(report: RestoreReport) -> dict[str, RestoreItemStatus]:
    return {str(i.target): i.status for i in report.items}


def test_deleted_file_comes_back_verified(world: World) -> None:
    world.back_up(**{"a.txt": b"alpha", "Docs__b.txt": b"beta"})
    world.pc.remove_file(p("Docs/b.txt"))
    plan = world.plan(world.latest())
    assert actions(plan) == {"Docs/b.txt": A.CREATE, "a.txt": A.IDENTICAL}
    report = world.restore(plan)
    assert report.status is OperationStatus.COMPLETED
    assert statuses(report) == {"Docs/b.txt": S.RESTORED, "a.txt": S.IDENTICAL}
    assert world.read(world.pc, "Docs/b.txt") == b"beta"
    assert world.log.status(report.operation_id) is OperationStatus.COMPLETED
    assert [s for _, s, _ in world.log.items(report.operation_id)] == ["restored", "identical"]


def test_old_version_replaces_current_file_after_protection(world: World) -> None:
    world.back_up(**{"r.txt": b"version 1"})
    world.back_up(**{"r.txt": b"version 2!"})
    world.pc.add_file(p("r.txt"), b"version 3, not backed up")
    file_id = world.backups.tracked_files(world.set.id)[p("r.txt")].file_id
    first = world.retention.versions_of_file(world.volume_id, file_id)[0]
    request = RestoreRequest(p("r.txt"), first.path, first.sha256, first.size_bytes)
    plan = world.plan([request])
    assert actions(plan) == {"r.txt": A.REPLACE}
    report = world.restore(plan)
    (item,) = report.items
    assert item.status is S.RESTORED
    assert item.protection == p("r.txt")
    assert world.read(world.pc, "r.txt") == b"version 1"
    assert world.read(world.safe, "r.txt") == b"version 3, not backed up"
    (_, _, reason) = world.log.items(report.operation_id)[0]
    assert "previous file kept" in (reason or "")


def test_no_protection_means_no_replacement(world: World) -> None:
    world.back_up(**{"r.txt": b"saved"})
    world.pc.add_file(p("r.txt"), b"edited since")
    report = world.restore(world.plan(world.latest()), protection=False)
    assert statuses(report) == {"r.txt": S.BLOCKED}
    assert report.status is OperationStatus.PARTIAL
    assert world.read(world.pc, "r.txt") == b"edited since"
    assert not exists(world.pc, f"r.txt{PART_SUFFIX}")


def test_failing_protection_copy_keeps_the_current_file(world: World) -> None:
    world.back_up(**{"r.txt": b"saved"})
    world.pc.add_file(p("r.txt"), b"edited since")
    world.safe.fail_next_write()
    report = world.restore(world.plan(world.latest()))
    assert statuses(report) == {"r.txt": S.BLOCKED}
    assert world.read(world.pc, "r.txt") == b"edited since"


def test_damaged_copy_on_the_drive_is_never_restored(world: World) -> None:
    world.back_up(**{"r.txt": b"good data"})
    world.key.add_file(p(f"{ROOT}/r.txt"), b"bad! data")  # same size, other content
    world.pc.remove_file(p("r.txt"))
    report = world.restore(world.plan(world.latest()))
    (item,) = report.items
    assert item.status is S.ERROR
    assert "damaged" in (item.reason or "")
    assert not exists(world.pc, "r.txt")
    assert not exists(world.pc, f"r.txt{PART_SUFFIX}")


def test_corrupted_read_back_is_never_finalised(world: World) -> None:
    world.back_up(**{"r.txt": b"good data"})
    world.pc.remove_file(p("r.txt"))
    plan = world.plan(world.latest())
    world.pc.corrupt_next_read()
    report = world.restore(plan)
    assert statuses(report) == {"r.txt": S.ERROR}
    assert not exists(world.pc, "r.txt")


def test_missing_copy_is_blocked_in_the_plan(world: World) -> None:
    world.back_up(**{"r.txt": b"data"})
    world.key.remove_file(p(f"{ROOT}/r.txt"))
    plan = world.plan(world.latest())
    assert plan.items[0].action is A.BLOCKED
    assert "not on the drive" in (plan.items[0].reason or "")


def test_only_one_folder(world: World) -> None:
    world.back_up(**{"a.txt": b"a", "Docs__b.txt": b"b", "Docs__Sub__c.txt": b"c"})
    assert sorted(str(r.target) for r in world.latest("Docs")) == ["Docs/Sub/c.txt", "Docs/b.txt"]
    assert [str(r.target) for r in world.latest("a.txt")] == ["a.txt"]


def test_interrupted_restore_resumes_with_what_remains(world: World) -> None:
    world.back_up(**{"a.txt": b"a", "b.txt": b"b", "c.txt": b"c"})
    for name in ("a.txt", "b.txt", "c.txt"):
        world.pc.remove_file(p(name))
    report = world.restore(world.plan(world.latest()), cancel_after=1)
    assert report.status is OperationStatus.CANCELLED
    assert statuses(report) == {"a.txt": S.RESTORED}
    again = world.plan(world.latest())
    assert actions(again) == {"a.txt": A.IDENTICAL, "b.txt": A.CREATE, "c.txt": A.CREATE}
    assert world.restore(again).status is OperationStatus.COMPLETED


def test_refusals_before_any_write(world: World) -> None:
    world.back_up(**{"a.txt": b"a"})
    world.pc.remove_file(p("a.txt"))
    small = plan_restore(world.latest(), world.key, world.pc, free_bytes=0, reserve_bytes=0)
    with pytest.raises(InsufficientSpaceError):
        world.restore(small)
    plan = world.plan(world.latest())
    engine = RestoreEngine(world.log, clock=lambda: T0)
    with pytest.raises(InvalidOperationError):
        engine.run(
            plan,
            drive=world.key,
            drive_volume_id=new_volume_id(),
            identification=world.identification(),
            target=world.pc,
            protection=world.safe,
        )
    assert not exists(world.pc, "a.txt")


def test_real_folders(world: World, tmp_path: Path) -> None:
    pc_root = tmp_path / "Docs"
    pc_root.mkdir()
    (pc_root / "note.txt").write_bytes(b"first")
    key_root = tmp_path / "key"
    key_root.mkdir()
    safe_root = tmp_path / "safe"
    safe_root.mkdir()
    world.pc = LocalVolumeAdapter(pc_root, new_volume_id(), label="pc")  # type: ignore[assignment]
    world.key = LocalVolumeAdapter(key_root, world.volume_id, label="key")  # type: ignore[assignment]
    world.safe = LocalVolumeAdapter(safe_root, new_volume_id(), label="safe")  # type: ignore[assignment]
    world.back_up()
    (pc_root / "note.txt").write_bytes(b"ruined by mistake")
    report = world.restore(world.plan(world.latest()))
    assert statuses(report) == {"note.txt": S.RESTORED}
    assert (pc_root / "note.txt").read_bytes() == b"first"
    assert (safe_root / "note.txt").read_bytes() == b"ruined by mistake"
    assert not list(pc_root.rglob(f"*{PART_SUFFIX}"))


def test_unverified_protection_copy_keeps_the_current_file(world: World) -> None:
    world.back_up(**{"r.txt": b"saved"})
    world.pc.add_file(p("r.txt"), b"edited since")
    plan = world.plan(world.latest())
    world.safe.corrupt_next_read()
    report = world.restore(plan)
    (item,) = report.items
    assert item.status is S.BLOCKED
    assert "could not be verified" in (item.reason or "")
    assert world.read(world.pc, "r.txt") == b"edited since"
