"""How well each file is protected (milestone 09 m, D09-g)."""

import os
from datetime import datetime
from pathlib import Path

import pytest
from tests.integration.lab_world import FakeProbe, Session, drive

from syncforge.application.first_run import Progress, StopRequest
from syncforge.application.protected import CopyState, FolderProtection, Level
from syncforge.domain.enums import SetPolicy
from syncforge.domain.volumes import SystemHints
from syncforge.infrastructure.drive_care import DriveCare
from syncforge.infrastructure.first_run import Choice, FirstRun
from syncforge.infrastructure.protected_data import ProtectedData
from syncforge.infrastructure.protections import Protections

pytestmark = pytest.mark.integration


class World:
    def __init__(self, tmp_path: Path, lab: Session) -> None:
        self.lab = lab
        self.tmp = tmp_path
        self.docs = tmp_path / "Documents"
        (self.docs / "Factures").mkdir(parents=True)
        (self.docs / "lettre.txt").write_text("bonjour", encoding="utf-8")
        (self.docs / "Factures" / "janvier.txt").write_text("janvier!", encoding="utf-8")
        self.key = drive(tmp_path / "D")
        self.other = drive(
            tmp_path / "E", label="AUTRE", hints=SystemHints("AAAA-BBBB", "exFAT", 10**9)
        )
        self.probe = FakeProbe(self.key, self.other)
        self.catalog_path = tmp_path / "lab.sqlite3"
        self.data = ProtectedData(self.catalog_path, clock=self.clock)
        self.protections = Protections(
            self.catalog_path, self.probe, pc_store=tmp_path / "store", clock=self.clock
        )

    def clock(self) -> datetime:
        return self.lab.now

    def protect(self, policy: SetPolicy, mount_point: str | None = None) -> None:
        setup = FirstRun(
            self.catalog_path, self.probe, pc_store=self.tmp / "store", clock=self.clock
        )
        choice = Choice(self.docs, mount_point or self.key.mount_point, policy)
        assert setup.start(choice, Progress(), StopRequest()).done

    def folder(self) -> FolderProtection:
        (folder,) = self.data.folders()
        return folder

    def levels(self) -> dict[str, Level]:
        return {f.path: f.level for f in self.folder().files}


def test_one_drive_is_a_single_copy_then_changes_and_new_files_show(
    lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    world.protect(SetPolicy.VERSIONED)
    assert world.levels() == {"Factures/janvier.txt": Level.SINGLE, "lettre.txt": Level.SINGLE}
    (world.docs / "lettre.txt").write_text("bonjour, encore", encoding="utf-8")
    (world.docs / "nouveau.txt").write_text("neuf", encoding="utf-8")
    folder = world.folder()
    assert [(f.path, f.level) for f in folder.files] == [
        ("nouveau.txt", Level.NEVER),  # most at risk first
        ("lettre.txt", Level.OLDER),
        ("Factures/janvier.txt", Level.SINGLE),
    ]
    assert folder.worst is Level.NEVER and folder.count(Level.SINGLE) == 1
    (copy,) = next(f for f in folder.files if f.path == "lettre.txt").copies
    assert copy.state is CopyState.OLDER and copy.drive_label == "KEY"
    assert copy.path_on_drive == "SyncForge Backups/Documents/lettre.txt"
    assert world.protections.run_now("Documents", Progress(), StopRequest()).done
    assert set(world.levels().values()) == {Level.SINGLE}


def test_two_copies_on_the_same_drive_are_one(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.protect(SetPolicy.VERSIONED)
    world.protect(SetPolicy.MIRROR)
    folder = world.folder()
    assert len(folder.protections) == 2
    lettre = next(f for f in folder.files if f.path == "lettre.txt")
    assert len(lettre.copies) == 2 and lettre.drives == 1
    assert lettre.level is Level.SINGLE


def test_copies_on_two_drives_are_several(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.protect(SetPolicy.VERSIONED)
    world.protect(SetPolicy.MIRROR, world.other.mount_point)
    assert set(world.levels().values()) == {Level.SEVERAL}
    lettre = next(f for f in world.folder().files if f.path == "lettre.txt")
    assert {c.drive_label for c in lettre.copies} == {"KEY", "AUTRE"} and lettre.drives == 2
    (world.docs / "lettre.txt").write_text("changé", encoding="utf-8")
    assert world.levels()["lettre.txt"] is Level.OLDER  # both copies are older now


def test_a_copy_found_damaged_is_said(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.protect(SetPolicy.VERSIONED)
    copy = Path(world.key.mount_point) / "SyncForge Backups" / "Documents" / "lettre.txt"
    copy.write_text("BONJOUR", encoding="utf-8")
    (record,) = [r for r in lab.registry.all_records() if r.label == "KEY"]
    DriveCare(world.catalog_path, world.probe, clock=world.clock).verify(
        record.volume_id, Progress(), StopRequest()
    )
    assert world.levels()["lettre.txt"] is Level.DAMAGED
    assert world.levels()["Factures/janvier.txt"] is Level.SINGLE


def test_excluded_files_are_counted_apart(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.protect(SetPolicy.VERSIONED)
    world.protections.add_rule("Documents", "*.tmp")
    (world.docs / "brouillon.tmp").write_text("x", encoding="utf-8")
    folder = world.folder()
    assert folder.excluded == 1 and "brouillon.tmp" not in {f.path for f in folder.files}


def test_the_two_way_pair_counts_as_a_copy(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.protect(SetPolicy.TWO_WAY)
    assert set(world.levels().values()) == {Level.SINGLE}
    lettre = next(f for f in world.folder().files if f.path == "lettre.txt")
    (copy,) = lettre.copies
    assert copy.policy is SetPolicy.TWO_WAY and copy.copied_at is not None
    assert copy.path_on_drive == "SyncForge Sync/Documents/lettre.txt"
    (world.docs / "lettre.txt").write_text("changé", encoding="utf-8")
    assert world.levels()["lettre.txt"] is Level.OLDER


def test_a_folder_gone_from_the_computer_is_said(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.protect(SetPolicy.VERSIONED)
    world.docs.rename(tmp_path / "Ailleurs")
    folder = world.folder()
    assert folder.missing and folder.files == () and folder.worst is None


def test_nothing_is_written(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.protect(SetPolicy.VERSIONED)

    def snapshot() -> dict[str, tuple[int, int]]:
        return {
            str(p): (p.stat().st_size, p.stat().st_mtime_ns)
            for root in (world.docs, Path(world.key.mount_point))
            for p in root.rglob("*")
            if p.is_file()
        }

    before = snapshot()
    changes = os.stat(world.catalog_path).st_size
    world.data.folders()
    assert snapshot() == before and os.stat(world.catalog_path).st_size == changes


def test_a_two_way_copy_found_damaged_is_said(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.protect(SetPolicy.TWO_WAY)
    key_side = Path(world.key.mount_point) / "SyncForge Sync" / "Documents" / "lettre.txt"
    stat = key_side.stat()
    key_side.write_text("BONJOUR", encoding="utf-8")
    os.utime(key_side, ns=(stat.st_atime_ns, stat.st_mtime_ns))  # same size and time
    (record,) = [r for r in lab.registry.all_records() if r.label == "KEY"]
    DriveCare(world.catalog_path, world.probe, clock=world.clock).verify(
        record.volume_id, Progress(), StopRequest()
    )
    assert world.levels()["lettre.txt"] is Level.DAMAGED
