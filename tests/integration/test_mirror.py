"""One-way mirror: planning, certain moves by rename, confirmed deletions to the trash."""

import hashlib
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from syncforge.application.errors import InvalidOperationError
from syncforge.domain.backups import BackupSet
from syncforge.domain.enums import (
    BackupItemStatus,
    IdentificationVerdict,
    OperationStatus,
    RetentionVerdict,
    SetPolicy,
)
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.paths import RelativePath, make_relative_path
from syncforge.domain.retention import judge
from syncforge.domain.volumes import Identification, ManifestMissing, SystemHints, VolumeObservation
from syncforge.engines.backup import BackupEngine, BackupReport
from syncforge.engines.mirror import MirrorPlan, plan_mirror
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import open_catalog
from syncforge.infrastructure.catalog.retention import SqliteRetentionCatalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter
from syncforge.infrastructure.testing.fake_volume import FakeVolumeAdapter

pytestmark = pytest.mark.integration
S = BackupItemStatus
T0 = datetime(2026, 12, 8, 18, 0, tzinfo=UTC)
ROOT = "SyncForge Mirrors/Docs"


def p(value: str) -> RelativePath:
    return make_relative_path(value)


class Mirror:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.now = T0
        self.volume_id = new_volume_id()
        SqliteVolumeRegistry(db).enrol(
            self.volume_id, label="KEY", hints=SystemHints(), mount_point="D:\\", at=T0
        )
        self.catalog = SqliteBackupCatalog(db)
        self.retention = SqliteRetentionCatalog(db)
        self.set: BackupSet = self.catalog.create_set(
            "Docs mirror",
            source_root="C:\\Docs",
            destination_volume_id=self.volume_id,
            destination_root=p(ROOT),
            at=T0,
            policy=SetPolicy.MIRROR,
        )
        self.source = FakeVolumeAdapter(new_volume_id(), capacity_bytes=10**9)
        self.key = FakeVolumeAdapter(self.volume_id, capacity_bytes=10**9)

    def identification(self) -> Identification:
        observation = VolumeObservation("D:\\", "KEY", SystemHints(), ManifestMissing())
        return Identification(
            observation, IdentificationVerdict.RECOGNIZED, self.volume_id, (), "test"
        )

    def plan(self) -> MirrorPlan:
        return plan_mirror(self.source, self.catalog.tracked_files(self.set.id))

    def run(
        self, plan: MirrorPlan | None = None, *, confirm_deletions: bool = False
    ) -> BackupReport:
        plan = plan or self.plan()
        engine = BackupEngine(self.catalog, clock=lambda: self.now, free_space_reserve=0)
        return engine.run(
            self.set,
            self.source,
            self.key,
            self.identification(),
            moves=plan.moves,
            trash=plan.deletions if confirm_deletions else (),
        )

    def move_source(self, old: str, new: str) -> None:
        with self.source.open_read(p(old)) as stream:
            content = stream.read()
        self.source.remove_file(p(old))
        self.source.add_file(p(new), content)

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

    def read(self, path: str) -> bytes:
        with self.key.open_read(p(f"{ROOT}/{path}")) as stream:
            return stream.read()


def statuses(report: BackupReport) -> dict[str, BackupItemStatus]:
    return {str(i.path): i.status for i in report.items if i.status is not S.UNCHANGED}


@pytest.fixture
def mirror(tmp_path: Path) -> Iterator[Mirror]:
    db = open_catalog(tmp_path / "catalog.sqlite3", application_version="0.6.0")
    yield Mirror(db)
    db.close()


def populated(mirror: Mirror) -> None:
    mirror.source.add_file(p("notes.txt"), b"my notes")
    mirror.source.add_file(p("Photos/beach.jpg"), b"jpeg beach")
    mirror.run()


def test_first_plan_and_run(mirror: Mirror) -> None:
    mirror.source.add_file(p("notes.txt"), b"my notes")
    plan = mirror.plan()
    assert plan.new == [p("notes.txt")]
    assert not plan.is_empty
    assert statuses(mirror.run(plan)) == {"notes.txt": S.COPIED}
    assert mirror.plan().is_empty
    assert mirror.plan().unchanged == 1


def test_rename_is_reproduced_without_copying(mirror: Mirror) -> None:
    populated(mirror)
    mirror.move_source("notes.txt", "Archive/old notes.txt")
    plan = mirror.plan()
    assert plan.moves == [(p("notes.txt"), p("Archive/old notes.txt"))]
    assert plan.new == plan.deletions == []
    report = mirror.run(plan)
    assert statuses(report) == {"Archive/old notes.txt": S.MOVED}
    assert report.bytes_copied == 0
    assert report.status is OperationStatus.COMPLETED
    assert mirror.files() == ["Archive/old notes.txt", "Photos/beach.jpg"]
    assert mirror.read("Archive/old notes.txt") == b"my notes"
    assert mirror.plan().is_empty
    tracked = mirror.catalog.tracked_files(mirror.set.id)
    assert tracked[p("Archive/old notes.txt")].copy_path == p(f"{ROOT}/Archive/old notes.txt")


def test_ambiguous_moves_are_never_guessed(mirror: Mirror) -> None:
    mirror.source.add_file(p("a.txt"), b"same")
    mirror.source.add_file(p("b.txt"), b"same")
    mirror.run()
    mirror.move_source("a.txt", "c.txt")
    mirror.move_source("b.txt", "d.txt")
    plan = mirror.plan()
    assert plan.moves == []
    assert plan.new == [p("c.txt"), p("d.txt")]
    assert plan.deletions == [p("a.txt"), p("b.txt")]


def test_deletion_waits_for_a_yes(mirror: Mirror) -> None:
    populated(mirror)
    mirror.source.remove_file(p("notes.txt"))
    plan = mirror.plan()
    assert plan.deletions == [p("notes.txt")]
    assert statuses(mirror.run(plan)) == {"notes.txt": S.KEPT}
    assert mirror.read("notes.txt") == b"my notes"
    assert mirror.plan().deletions == [p("notes.txt")]


def test_confirmed_deletion_goes_to_the_trash(mirror: Mirror) -> None:
    populated(mirror)
    mirror.source.remove_file(p("Photos/beach.jpg"))
    mirror.now = T0 + timedelta(hours=1)
    report = mirror.run(confirm_deletions=True)
    assert statuses(report) == {"Photos/beach.jpg": S.TRASHED}
    trash = "SyncForge Trash/Photos/beach.syncforge-d20261208-190000.jpg"
    assert mirror.files() == [trash, "notes.txt"]
    assert mirror.read(trash) == b"jpeg beach"
    assert mirror.plan().is_empty
    # the trashed copy ages from the moment it was trashed, and is never current
    copies = {
        str(j.copy.path): j.verdict
        for j in judge(
            mirror.retention.stored_versions(mirror.volume_id), now=mirror.now + timedelta(days=6)
        )
    }
    assert copies[f"{ROOT}/{trash}"] is RetentionVerdict.RECENT
    later = {
        str(j.copy.path): j.verdict
        for j in judge(
            mirror.retention.stored_versions(mirror.volume_id), now=mirror.now + timedelta(days=400)
        )
    }
    assert later[f"{ROOT}/{trash}"] is RetentionVerdict.PRUNABLE
    assert later[f"{ROOT}/notes.txt"] is RetentionVerdict.CURRENT


def test_file_coming_back_after_the_trash_is_copied_again(mirror: Mirror) -> None:
    populated(mirror)
    mirror.source.remove_file(p("notes.txt"))
    mirror.run(confirm_deletions=True)
    mirror.source.add_file(p("notes.txt"), b"my notes")
    assert mirror.plan().new == [p("notes.txt")]
    assert statuses(mirror.run()) == {"notes.txt": S.COPIED}


def test_modified_file_keeps_its_old_version(mirror: Mirror) -> None:
    populated(mirror)
    mirror.source.add_file(p("notes.txt"), b"my notes, edited")
    assert mirror.plan().modified == [p("notes.txt")]
    assert statuses(mirror.run()) == {"notes.txt": S.COPIED}
    assert any(f.startswith("SyncForge Versions/notes.syncforge-v") for f in mirror.files())


def test_move_no_longer_certain_falls_back_safely(mirror: Mirror) -> None:
    populated(mirror)
    mirror.move_source("notes.txt", "renamed.txt")
    plan = mirror.plan()
    mirror.key.add_file(p(f"{ROOT}/renamed.txt"), b"someone else's file")  # collision
    report = mirror.run(plan)
    assert statuses(report) == {"renamed.txt": S.COPIED, "notes.txt": S.KEPT}
    assert mirror.read("notes.txt") == b"my notes"
    assert any(f.startswith("SyncForge Versions/renamed.syncforge-v") for f in mirror.files())


def test_trash_refuses_a_copy_changed_on_the_drive(mirror: Mirror) -> None:
    populated(mirror)
    mirror.source.remove_file(p("notes.txt"))
    mirror.key.add_file(p(f"{ROOT}/notes.txt"), b"edited on the key")
    report = mirror.run(confirm_deletions=True)
    (item,) = [i for i in report.items if i.status is not S.UNCHANGED]
    assert item.status is S.ERROR
    assert "another content" in (item.reason or "")
    assert mirror.read("notes.txt") == b"edited on the key"
    assert report.status is OperationStatus.PARTIAL


def test_versioned_backups_never_move_or_delete(mirror: Mirror) -> None:
    backup = mirror.catalog.create_set(
        "Docs backup",
        source_root="C:\\Docs",
        destination_volume_id=mirror.volume_id,
        destination_root=p("SyncForge Backups/Docs"),
        at=T0,
    )
    engine = BackupEngine(mirror.catalog, clock=lambda: T0, free_space_reserve=0)
    with pytest.raises(InvalidOperationError):
        engine.run(backup, mirror.source, mirror.key, mirror.identification(), trash=[p("x")])
    with pytest.raises(InvalidOperationError):
        engine.run(
            backup, mirror.source, mirror.key, mirror.identification(), moves=[(p("a"), p("b"))]
        )


def test_real_folders_rename_and_trash(mirror: Mirror, tmp_path: Path) -> None:
    source_root = tmp_path / "Docs"
    source_root.mkdir()
    (source_root / "a.txt").write_bytes(b"alpha")
    (source_root / "b.txt").write_bytes(b"beta")
    key_root = tmp_path / "key"
    key_root.mkdir()
    mirror.source = LocalVolumeAdapter(source_root, new_volume_id(), label="Docs")  # type: ignore[assignment]
    mirror.key = LocalVolumeAdapter(key_root, mirror.volume_id, label="KEY")  # type: ignore[assignment]
    mirror.run()
    (source_root / "a.txt").rename(source_root / "renamed.txt")
    (source_root / "b.txt").unlink()
    report = mirror.run(confirm_deletions=True)
    assert statuses(report) == {"renamed.txt": S.MOVED, "b.txt": S.TRASHED}
    base = key_root / "SyncForge Mirrors" / "Docs"
    assert (base / "renamed.txt").read_bytes() == b"alpha"
    assert not (base / "a.txt").exists()
    (trashed,) = (base / "SyncForge Trash").iterdir()
    assert hashlib.sha256(trashed.read_bytes()).hexdigest() == hashlib.sha256(b"beta").hexdigest()


def test_move_is_dropped_if_the_file_changed_after_planning(mirror: Mirror) -> None:
    populated(mirror)
    mirror.move_source("notes.txt", "renamed.txt")
    plan = mirror.plan()
    assert plan.moves == [(p("notes.txt"), p("renamed.txt"))]
    mirror.source.add_file(p("renamed.txt"), b"MY NOTES")  # same size, other content
    report = mirror.run(plan)
    assert statuses(report) == {"renamed.txt": S.COPIED, "notes.txt": S.KEPT}
    assert mirror.read("notes.txt") == b"my notes"
    assert mirror.read("renamed.txt") == b"MY NOTES"
