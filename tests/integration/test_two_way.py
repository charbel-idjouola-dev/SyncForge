"""Two-way synchronisation: both directions, protections, deletions, conflicts (06 b)."""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from syncforge.application.errors import InvalidOperationError
from syncforge.application.ports.sync import SyncPair
from syncforge.domain.enums import ConflictChoice, IdentificationVerdict
from syncforge.domain.enums import SyncAction as A
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.paths import RelativePath, make_relative_path
from syncforge.domain.volumes import Identification, ManifestMissing, SystemHints, VolumeObservation
from syncforge.engines.two_way import SyncReport, TwoWaySync, conflict_name
from syncforge.infrastructure.catalog.database import open_catalog
from syncforge.infrastructure.catalog.sync import SqliteSyncCatalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.testing.fake_volume import FakeVolumeAdapter

pytestmark = pytest.mark.integration
T0 = datetime(2026, 12, 8, 20, 0, tzinfo=UTC)
ROOT = "SyncForge Sync/Work"


def p(value: str) -> RelativePath:
    return make_relative_path(value)


def k(value: str) -> RelativePath:
    return p(f"{ROOT}/{value}")


class World:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.now = T0
        self.volume_id = new_volume_id()
        SqliteVolumeRegistry(db).enrol(
            self.volume_id, label="KEY", hints=SystemHints(), mount_point="D:\\", at=T0
        )
        self.catalog = SqliteSyncCatalog(db)
        self.pair: SyncPair = self.catalog.create_pair(
            "Work sync", pc_root="C:\\Work", volume_id=self.volume_id, key_root=p(ROOT), at=T0
        )
        self.pc = FakeVolumeAdapter(new_volume_id(), capacity_bytes=10**9)
        self.key = FakeVolumeAdapter(self.volume_id, capacity_bytes=10**9)
        self.store = FakeVolumeAdapter(new_volume_id(), capacity_bytes=10**9)
        self.verdict = IdentificationVerdict.RECOGNIZED
        self.engine = TwoWaySync(self.catalog, clock=lambda: self.now)

    def identification(self) -> Identification:
        observation = VolumeObservation("D:\\", "KEY", SystemHints(), ManifestMissing())
        return Identification(observation, self.verdict, self.volume_id, (), "test")

    def sync(self, *, deletions: bool = False) -> SyncReport:
        self.now += timedelta(minutes=1)
        plan = self.engine.plan(self.pair, self.pc, self.key)
        return self.engine.run(
            self.pair,
            plan,
            pc=self.pc,
            key=self.key,
            pc_store=self.store,
            identification=self.identification(),
            apply_deletions=deletions,
        )

    def resolve(self, path: str, choice: ConflictChoice) -> RelativePath | None:
        self.now += timedelta(minutes=1)
        return self.engine.resolve(
            self.pair,
            p(path),
            choice,
            pc=self.pc,
            key=self.key,
            pc_store=self.store,
            identification=self.identification(),
        )


def read(fs: FakeVolumeAdapter, path: RelativePath) -> bytes:
    with fs.open_read(path) as stream:
        return stream.read()


def names(fs: FakeVolumeAdapter, folder: str) -> list[str]:
    return sorted(e.path.name for e in fs.list_directory(p(folder)))


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    db = open_catalog(tmp_path / "catalog.sqlite3", application_version="0.9.0")
    w = World(db)
    w.pc.add_file(p("a.txt"), b"alpha")
    w.pc.add_file(p("Sub/b.txt"), b"beta")
    w.key.add_file(k("c.txt"), b"from the key")
    report = w.sync()
    assert report.count(A.TO_KEY) == 2
    assert report.count(A.TO_PC) == 1
    yield w
    db.close()


def test_first_sync_joins_both_sides(world: World) -> None:
    assert read(world.key, k("Sub/b.txt")) == b"beta"
    assert read(world.pc, p("c.txt")) == b"from the key"
    assert world.sync().items == []  # nothing left to do


def test_modified_on_the_computer_keeps_the_old_drive_copy(world: World) -> None:
    world.pc.add_file(p("a.txt"), b"alpha 2")
    report = world.sync()
    assert report.count(A.TO_KEY) == 1
    assert read(world.key, k("a.txt")) == b"alpha 2"
    versions = names(world.key, f"{ROOT}/SyncForge Versions")
    assert len(versions) == 1
    assert versions[0].startswith("a.syncforge-v")


def test_modified_on_the_drive_protects_the_computer_file_first(world: World) -> None:
    world.key.add_file(k("a.txt"), b"edited on another computer")
    report = world.sync()
    assert report.count(A.TO_PC) == 1
    assert read(world.pc, p("a.txt")) == b"edited on another computer"
    (saved,) = names(world.store, "Sync versions/Work sync")
    assert read(world.store, p(f"Sync versions/Work sync/{saved}")) == b"alpha"


def test_dates_alone_change_nothing(world: World) -> None:
    world.pc.add_file(p("a.txt"), b"alpha")  # same content, new modification time
    world.key.add_file(k("c.txt"), b"from the key")
    assert world.sync().items == []


def test_deletions_are_only_proposed_then_go_to_a_trash(world: World) -> None:
    world.pc.remove_file(p("a.txt"))
    world.key.remove_file(k("c.txt"))
    proposed = world.sync()
    assert proposed.count(A.DELETE_ON_KEY, done=False) == 1
    assert proposed.count(A.DELETE_ON_PC, done=False) == 1
    assert proposed.failed == []
    assert read(world.key, k("a.txt")) == b"alpha"
    assert read(world.pc, p("c.txt")) == b"from the key"

    applied = world.sync(deletions=True)
    assert applied.count(A.DELETE_ON_KEY) == 1
    assert applied.count(A.DELETE_ON_PC) == 1
    (trashed,) = names(world.key, f"{ROOT}/SyncForge Trash")
    assert trashed.startswith("a.syncforge-d")
    (kept,) = names(world.store, "Sync trash/Work sync")
    assert read(world.store, p(f"Sync trash/Work sync/{kept}")) == b"from the key"
    assert world.sync().items == []


def test_a_modification_wins_over_a_deletion(world: World) -> None:
    world.pc.remove_file(p("a.txt"))
    world.key.add_file(k("a.txt"), b"still needed")
    report = world.sync(deletions=True)
    assert report.count(A.TO_PC) == 1
    assert read(world.pc, p("a.txt")) == b"still needed"


def test_both_deleted_is_forgotten(world: World) -> None:
    world.pc.remove_file(p("a.txt"))
    world.key.remove_file(k("a.txt"))
    assert world.sync().count(A.FORGET) == 1
    assert world.sync().items == []


def conflict(world: World) -> None:
    world.pc.add_file(p("a.txt"), b"computer version")
    world.key.add_file(k("a.txt"), b"drive version")
    report = world.sync()
    assert report.count(A.CONFLICT, done=False) == 1
    assert report.failed == []
    assert read(world.pc, p("a.txt")) == b"computer version"
    assert read(world.key, k("a.txt")) == b"drive version"
    # suspended: a second pass changes nothing
    assert world.sync().count(A.CONFLICT, done=False) == 1
    assert list(world.catalog.open_conflicts(world.pair.id)) == [p("a.txt")]


def test_conflict_keep_the_computer(world: World) -> None:
    conflict(world)
    assert world.resolve("a.txt", ConflictChoice.PC) is None
    assert read(world.key, k("a.txt")) == b"computer version"
    (old,) = names(world.key, f"{ROOT}/SyncForge Versions")
    assert read(world.key, k(f"SyncForge Versions/{old}")) == b"drive version"
    assert world.catalog.open_conflicts(world.pair.id) == {}
    assert world.sync().items == []


def test_conflict_keep_the_drive(world: World) -> None:
    conflict(world)
    world.resolve("a.txt", ConflictChoice.KEY)
    assert read(world.pc, p("a.txt")) == b"drive version"
    (old,) = names(world.store, "Sync versions/Work sync")
    assert read(world.store, p(f"Sync versions/Work sync/{old}")) == b"computer version"
    assert world.sync().items == []


def test_conflict_keep_both(world: World) -> None:
    conflict(world)
    renamed = world.resolve("a.txt", ConflictChoice.BOTH)
    assert str(renamed) == "a (key 2026-12-08).txt"
    for fs, path in ((world.pc, p("a.txt")), (world.key, k("a.txt"))):
        assert read(fs, path) == b"computer version"
    assert read(world.pc, p("a (key 2026-12-08).txt")) == b"drive version"
    assert read(world.key, k("a (key 2026-12-08).txt")) == b"drive version"
    assert world.sync().items == []


def test_conflict_refused_if_the_file_changed_since(world: World) -> None:
    conflict(world)
    world.pc.add_file(p("a.txt"), b"computer version, edited again")
    with pytest.raises(InvalidOperationError, match="synchronise again"):
        world.resolve("a.txt", ConflictChoice.KEY)
    assert read(world.pc, p("a.txt")) == b"computer version, edited again"


def test_conflict_disappears_when_both_sides_agree(world: World) -> None:
    conflict(world)
    world.key.add_file(k("a.txt"), b"computer version")
    assert world.sync().count(A.CONVERGED) == 1
    assert world.catalog.open_conflicts(world.pair.id) == {}


def test_unreadable_file_is_never_a_deletion(world: World) -> None:
    world.pc.add_file(p("a.txt"), b"alpha 2")
    world.pc.fail_next_read()
    report = world.sync(deletions=True)
    assert report.items == []
    assert read(world.key, k("a.txt")) == b"alpha"


def test_a_destination_changed_after_the_plan_is_not_overwritten(world: World) -> None:
    world.pc.add_file(p("a.txt"), b"alpha 2")
    plan = world.engine.plan(world.pair, world.pc, world.key)
    world.key.add_file(k("a.txt"), b"edited meanwhile")
    report = world.engine.run(
        world.pair,
        plan,
        pc=world.pc,
        key=world.key,
        pc_store=world.store,
        identification=world.identification(),
        apply_deletions=False,
    )
    assert [i.note for i in report.failed] == ["changed since the plan: the destination"]
    assert read(world.key, k("a.txt")) == b"edited meanwhile"
    assert world.sync().count(A.CONFLICT, done=False) == 1


def test_a_source_changed_after_the_plan_is_not_copied(world: World) -> None:
    world.key.add_file(k("a.txt"), b"from the drive")
    plan = world.engine.plan(world.pair, world.pc, world.key)
    world.key.add_file(k("a.txt"), b"from the drive, again")
    report = world.engine.run(
        world.pair,
        plan,
        pc=world.pc,
        key=world.key,
        pc_store=world.store,
        identification=world.identification(),
        apply_deletions=False,
    )
    assert [i.note for i in report.failed] == ["changed since the plan: the source"]
    assert read(world.pc, p("a.txt")) == b"alpha"
    assert world.sync().count(A.TO_PC) == 1


def test_corrupted_copy_is_not_installed(world: World) -> None:
    world.pc.add_file(p("a.txt"), b"alpha 2")
    plan = world.engine.plan(world.pair, world.pc, world.key)
    world.key.corrupt_next_read()
    report = world.engine.run(
        world.pair,
        plan,
        pc=world.pc,
        key=world.key,
        pc_store=world.store,
        identification=world.identification(),
        apply_deletions=False,
    )
    assert len(report.failed) == 1
    assert read(world.key, k("a.txt")) == b"alpha"
    assert not [e for e in world.key.list_directory(p(ROOT)) if e.path.name.endswith("-part")]


def test_unrecognised_drive_is_never_written(world: World) -> None:
    world.pc.add_file(p("a.txt"), b"alpha 2")
    world.verdict = IdentificationVerdict.HINTS_MATCH
    with pytest.raises(InvalidOperationError):
        world.sync()
    assert read(world.key, k("a.txt")) == b"alpha"


def test_conflict_names() -> None:
    assert str(conflict_name(p("Docs/r.pdf"), T0)) == "Docs/r (key 2026-12-08).pdf"
    assert str(conflict_name(p("README"), T0, 2)) == "README (key 2026-12-08 2)"
