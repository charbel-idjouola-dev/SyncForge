"""Recovery without SyncForge: manifest, recovery files and the stand-alone tool (D08.5)."""

import json
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from syncforge.application.volumes.recovery_files import (
    RECOVERY_MANIFEST,
    encode_recovery_manifest,
    write_recovery_files,
)
from syncforge.domain.enums import IdentificationVerdict, SetPolicy
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.paths import make_relative_path
from syncforge.domain.recovery import CopyKind
from syncforge.domain.volumes import Identification, ManifestMissing, SystemHints, VolumeObservation
from syncforge.engines.backup import BackupEngine
from syncforge.engines.mirror import plan_mirror
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import open_catalog
from syncforge.infrastructure.catalog.recovery import SqliteRecoveryReader, logical_path
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter
from syncforge.infrastructure.recovery import tool_source

pytestmark = pytest.mark.integration
DAY1 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
DAY3 = DAY1 + timedelta(days=2)


@pytest.mark.parametrize(
    ("stored", "original"),
    [
        ("SyncForge Versions/Docs/report.syncforge-v20261208-153005.pdf", "Docs/report.pdf"),
        ("SyncForge Versions/a.syncforge-v20261208-153005-2.txt", "a.txt"),
        ("SyncForge Trash/Photos/beach.syncforge-d20261208-190000.jpg", "Photos/beach.jpg"),
        ("SyncForge Versions/README.syncforge-v20261208-153005", "README"),
        ("SyncForge Versions/a/archive.tar.syncforge-v20261208-153005.gz", "a/archive.tar.gz"),
        ("Docs/plain.txt", "Docs/plain.txt"),
    ],
)
def test_logical_path(stored: str, original: str) -> None:
    assert str(logical_path(make_relative_path(stored))) == original


class Drive:
    def __init__(self, db: sqlite3.Connection, tmp_path: Path) -> None:
        self.db = db
        self.now = DAY1
        self.volume_id = new_volume_id()
        SqliteVolumeRegistry(db).enrol(
            self.volume_id, label="KEY", hints=SystemHints(), mount_point="D:\\", at=DAY1
        )
        self.catalog = SqliteBackupCatalog(db)
        self.root = tmp_path / "key"
        self.root.mkdir()
        self.key = LocalVolumeAdapter(self.root, self.volume_id, label="KEY")
        self.docs = tmp_path / "Docs"
        self.docs.mkdir()
        self.work = tmp_path / "Work"
        self.work.mkdir()
        self.backup = self.catalog.create_set(
            "Docs",
            source_root=str(self.docs),
            destination_volume_id=self.volume_id,
            destination_root=make_relative_path("SyncForge Backups/Docs"),
            at=DAY1,
        )
        self.mirror = self.catalog.create_set(
            "Work mirror",
            source_root=str(self.work),
            destination_volume_id=self.volume_id,
            destination_root=make_relative_path("SyncForge Mirrors/Work"),
            at=DAY1,
            policy=SetPolicy.MIRROR,
        )

    def identification(self) -> Identification:
        observation = VolumeObservation("D:\\", "KEY", SystemHints(), ManifestMissing())
        return Identification(
            observation, IdentificationVerdict.RECOGNIZED, self.volume_id, (), "test"
        )

    def run(self, *, mirror: bool = False, confirm: bool = False) -> None:
        backup_set = self.mirror if mirror else self.backup
        source = LocalVolumeAdapter(
            self.work if mirror else self.docs, new_volume_id(), label="src"
        )
        plan = plan_mirror(source, self.catalog.tracked_files(backup_set.id))
        BackupEngine(self.catalog, clock=lambda: self.now, free_space_reserve=0).run(
            backup_set,
            source,
            self.key,
            self.identification(),
            moves=plan.moves if mirror else (),
            trash=plan.deletions if mirror and confirm else (),
        )

    def refresh(self) -> None:
        sets = SqliteRecoveryReader(self.db).sets_on(self.volume_id)
        manifest = encode_recovery_manifest(
            volume_id=self.volume_id,
            generated_at=self.now,
            application_version="0.7.1",
            sets=sets,
        )
        write_recovery_files(self.key, manifest=manifest, tool_source=tool_source())

    def tool(self, *args: str) -> subprocess.CompletedProcess[str]:
        script = self.root / ".syncforge" / "recovery" / "recover.py"
        return subprocess.run(
            [sys.executable, "-I", str(script), *args],
            capture_output=True,
            text=True,
            check=False,
            cwd=self.root.parent,
        )


@pytest.fixture
def drive(tmp_path: Path) -> Iterator[Drive]:
    db = open_catalog(tmp_path / "catalog.sqlite3", application_version="0.7.1")
    world = Drive(db, tmp_path)
    (world.docs / "report.txt").write_bytes(b"version 1")
    (world.docs / "Sub").mkdir()
    (world.docs / "Sub" / "b.txt").write_bytes(b"beta")
    world.run()
    (world.work / "keep.txt").write_bytes(b"keep")
    (world.work / "gone.txt").write_bytes(b"gone soon")
    world.run(mirror=True)
    world.now = DAY3
    (world.docs / "report.txt").write_bytes(b"version 2!")
    world.run()
    (world.work / "gone.txt").unlink()
    world.run(mirror=True, confirm=True)
    world.refresh()
    yield world
    db.close()


def test_reader_sees_current_versions_and_trash(drive: Drive) -> None:
    backup, mirror = SqliteRecoveryReader(drive.db).sets_on(drive.volume_id)
    report = next(f for f in backup.files if str(f.path) == "report.txt")
    assert [c.kind for c in report.copies] == [CopyKind.VERSION, CopyKind.CURRENT]
    gone = next(f for f in mirror.files if str(f.path) == "gone.txt")
    assert not gone.present
    assert [c.kind for c in gone.copies] == [CopyKind.TRASH]
    assert gone.copies[0].at == DAY3


def test_recovery_files_are_on_the_drive(drive: Drive) -> None:
    folder = drive.root / ".syncforge" / "recovery"
    assert sorted(p.name for p in folder.iterdir()) == [
        "README.txt",
        "recover.py",
        "recovery-manifest.json",
    ]
    document = json.loads((drive.root / str(RECOVERY_MANIFEST)).read_text(encoding="utf-8"))
    assert document["format"] == "syncforge-recovery"
    assert [s["name"] for s in document["sets"]] == ["Docs", "Work mirror"]
    assert "python recover.py verify" in (folder / "README.txt").read_text(encoding="utf-8")


def test_tool_lists_and_verifies(drive: Drive) -> None:
    listed = drive.tool("list")
    assert listed.returncode == 0
    assert "'Docs' (versioned)" in listed.stdout
    assert "1 files, 1 deleted" in listed.stdout
    verified = drive.tool("verify")
    assert verified.returncode == 0
    assert "5 copies verified, 0 damaged, 0 missing." in verified.stdout
    (drive.root / "SyncForge Backups" / "Docs" / "Sub" / "b.txt").write_bytes(b"BETA")
    damaged = drive.tool("verify")
    assert damaged.returncode == 1
    assert "DAMAGED  SyncForge Backups/Docs/Sub/b.txt" in damaged.stdout


def test_tool_extracts_latest_or_at_a_date(drive: Drive, tmp_path: Path) -> None:
    latest = tmp_path / "latest"
    result = drive.tool("extract", "Docs", str(latest))
    assert result.returncode == 0, result.stdout + result.stderr
    assert (latest / "report.txt").read_bytes() == b"version 2!"
    assert (latest / "Sub" / "b.txt").read_bytes() == b"beta"
    before = tmp_path / "before"
    assert drive.tool("extract", "Docs", str(before), "--at", "2026-12-02").returncode == 0
    assert (before / "report.txt").read_bytes() == b"version 1"
    again = drive.tool("extract", "Docs", str(latest))
    assert "0 files extracted and verified, 2 left as they were" in again.stdout


def test_tool_extracts_deleted_files_only_when_asked(drive: Drive, tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    drive.tool("extract", "Work mirror", str(plain))
    assert sorted(p.name for p in plain.iterdir()) == ["keep.txt"]
    full = tmp_path / "full"
    drive.tool("extract", "Work mirror", str(full), "--with-deleted")
    assert (full / "gone.txt").read_bytes() == b"gone soon"


def test_tool_refuses_to_write_on_the_drive_or_extract_damage(drive: Drive, tmp_path: Path) -> None:
    inside = drive.tool("extract", "Docs", str(drive.root / "out"))
    assert inside.returncode != 0
    assert "outside this drive" in inside.stderr
    assert drive.tool("extract", "Nope", str(tmp_path / "x")).returncode != 0
    (drive.root / "SyncForge Backups" / "Docs" / "Sub" / "b.txt").write_bytes(b"BETA")
    out = tmp_path / "out"
    result = drive.tool("extract", "Docs", str(out))
    assert result.returncode == 1
    assert "FAILED   Sub/b.txt" in result.stdout
    assert not (out / "Sub" / "b.txt").exists()
    assert not list(out.rglob("*.recover-part"))
