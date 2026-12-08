"""Retention catalog and clean-up engine on top of real backups (D03-a/b/c)."""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from syncforge.application.errors import InvalidOperationError
from syncforge.domain.enums import IdentificationVerdict, RetentionVerdict
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.paths import RelativePath, make_relative_path
from syncforge.domain.retention import CleanupPlan, StoredVersion, judge, plan_cleanup
from syncforge.domain.volumes import Identification, ManifestMissing, SystemHints, VolumeObservation
from syncforge.engines.backup import BackupEngine
from syncforge.engines.cleanup import CleanupEngine, CleanupReport
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import open_catalog
from syncforge.infrastructure.catalog.retention import SqliteRetentionCatalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.testing.fake_volume import FakeVolumeAdapter

pytestmark = pytest.mark.integration
R = RetentionVerdict
T0 = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
ROOT = "SyncForge Backups/Docs"


def p(value: str) -> RelativePath:
    return make_relative_path(value)


class World:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.now = T0
        self.volume_id = new_volume_id()
        SqliteVolumeRegistry(db).enrol(
            self.volume_id, label="KEY", hints=SystemHints(), mount_point="D:\\", at=T0
        )
        self.backups = SqliteBackupCatalog(db)
        self.retention = SqliteRetentionCatalog(db)
        self.set = self.backups.create_set(
            "Docs",
            source_root="C:\\Docs",
            destination_volume_id=self.volume_id,
            destination_root=p(ROOT),
            at=T0,
        )
        self.source = FakeVolumeAdapter(new_volume_id(), capacity_bytes=10**9)
        self.key = FakeVolumeAdapter(self.volume_id, capacity_bytes=10**9)
        self.verdict = IdentificationVerdict.RECOGNIZED

    def clock(self) -> datetime:
        return self.now

    def identification(self) -> Identification:
        observation = VolumeObservation("D:\\", "KEY", SystemHints(), ManifestMissing())
        return Identification(observation, self.verdict, self.volume_id, (), "test")

    def back_up(self, path: str, content: bytes, *, at: datetime) -> None:
        self.now = at
        self.source.add_file(p(path), content)
        BackupEngine(self.backups, clock=self.clock, free_space_reserve=0).run(
            self.set, self.source, self.key, self.identification()
        )

    def copies(self) -> list[StoredVersion]:
        return self.retention.stored_versions(self.volume_id)

    def clean(
        self, *, at: datetime, target: int | None = None
    ) -> tuple[CleanupPlan, CleanupReport]:
        plan = plan_cleanup(self.copies(), now=at, target_bytes=target)
        engine = CleanupEngine(self.retention, clock=self.clock)
        return plan, engine.execute(plan, self.volume_id, self.key, self.identification(), now=at)

    def files(self) -> list[str]:
        found: list[str] = []

        def walk(folder: RelativePath) -> None:
            for entry in self.key.list_directory(folder):
                if entry.kind.value == "directory":
                    walk(entry.path)
                else:
                    found.append(str(entry.path).removeprefix(ROOT + "/"))

        walk(p(ROOT))
        return sorted(found)


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    db = open_catalog(tmp_path / "catalog.sqlite3", application_version="0.5.0")
    yield World(db)
    db.close()


def three_versions(world: World) -> None:
    world.back_up("report.txt", b"version 1", at=T0)
    world.back_up("report.txt", b"version 2!", at=T0 + timedelta(hours=1))
    world.back_up("report.txt", b"version 3!!", at=T0 + timedelta(hours=2))


def test_catalog_sees_current_and_older_copies(world: World) -> None:
    three_versions(world)
    copies = world.copies()
    assert [(c.size_bytes, c.current) for c in copies] == [(9, False), (10, False), (11, True)]
    assert copies[2].path == p(f"{ROOT}/report.txt")
    assert all("SyncForge Versions" in c.path.parts for c in copies[:2])


def test_nothing_is_deleted_within_7_days(world: World) -> None:
    three_versions(world)
    plan, report = world.clean(at=T0 + timedelta(days=6))
    assert plan.copies == ()
    assert report.deleted == []
    assert len(world.files()) == 3


def test_after_10_days_only_the_last_of_the_day_survives(world: World) -> None:
    three_versions(world)
    plan, report = world.clean(at=T0 + timedelta(days=10))
    assert len(plan.copies) == 2
    assert [c.size_bytes for c in report.deleted] == [9, 10]
    assert world.files() == ["report.txt"]
    with world.key.open_read(p(f"{ROOT}/report.txt")) as stream:
        assert stream.read() == b"version 3!!"
    assert [path for path, _, _ in world.retention.deletions(world.volume_id)] == [
        str(c.path) for c in report.deleted
    ]
    assert [c.current for c in world.copies()] == [True]


def test_protected_version_survives_even_after_years(world: World) -> None:
    three_versions(world)
    first = world.copies()[0]
    assert world.retention.protect(first.version_id, at=T0, note="before the big change")
    assert not world.retention.protect(first.version_id, at=T0, note=None)
    _, report = world.clean(at=T0 + timedelta(days=3000))
    assert [c.size_bytes for c in report.deleted] == [10]
    assert first.path in [c.path for c in world.copies()]
    assert world.retention.unprotect(first.version_id)
    assert not world.retention.unprotect(first.version_id)
    _, report = world.clean(at=T0 + timedelta(days=3000))
    assert [c.size_bytes for c in report.deleted] == [9]


def test_protection_added_after_the_plan_is_respected(world: World) -> None:
    three_versions(world)
    later = T0 + timedelta(days=400)
    plan = plan_cleanup(world.copies(), now=later)
    world.retention.protect(plan.copies[0].version_id, at=T0, note=None)
    report = CleanupEngine(world.retention, clock=world.clock).execute(
        plan, world.volume_id, world.key, world.identification(), now=later
    )
    assert [c.size_bytes for c in report.deleted] == [10]
    ((skipped, reason),) = report.skipped
    assert skipped.size_bytes == 9
    assert "protected" in reason


def test_a_file_changed_on_the_drive_is_never_deleted(world: World) -> None:
    three_versions(world)
    old = world.copies()[0]
    world.key.add_file(old.path, b"version X")  # same size, other content
    _, report = world.clean(at=T0 + timedelta(days=400))
    assert [c.size_bytes for c in report.deleted] == [10]
    assert report.skipped[0][1] == "The file on the drive has another content."
    world.key.remove_file(old.path)
    _, report = world.clean(at=T0 + timedelta(days=400))
    assert report.skipped[0][1] == "The file is no longer on the drive."


def test_cleanup_is_refused_on_an_unrecognised_drive(world: World) -> None:
    three_versions(world)
    world.verdict = IdentificationVerdict.HINTS_MATCH
    with pytest.raises(InvalidOperationError):
        world.clean(at=T0 + timedelta(days=400))
    assert len(world.files()) == 3


def test_a_target_deletes_only_what_is_needed(world: World) -> None:
    three_versions(world)
    plan, report = world.clean(at=T0 + timedelta(days=400), target=5)
    assert plan.enough
    assert [c.size_bytes for c in report.deleted] == [9]


def test_deletion_log_is_append_only(world: World) -> None:
    three_versions(world)
    world.clean(at=T0 + timedelta(days=400))
    db = world.retention._db  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(sqlite3.Error):
        db.execute("DELETE FROM copy_deletions")
    with pytest.raises(sqlite3.Error):
        db.execute("UPDATE copy_deletions SET reason = 'x'")


def test_judging_the_real_catalog(world: World) -> None:
    three_versions(world)
    verdicts = [j.verdict for j in judge(world.copies(), now=T0 + timedelta(days=10))]
    assert verdicts == [R.PRUNABLE, R.PRUNABLE, R.CURRENT]
