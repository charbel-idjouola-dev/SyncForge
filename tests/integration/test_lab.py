"""Volume lab commands, with a fake probe pointing at temporary folders."""

import io
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from syncforge.application.ports.volumes import DriveType, ProbedVolume
from syncforge.domain.enums import VolumeEventKind
from syncforge.domain.volumes import SystemHints
from syncforge.infrastructure.catalog.database import open_catalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.interfaces.cli.lab import FAILED, OK, REFUSED, Lab, run, take_run_lock

pytestmark = pytest.mark.integration
HINTS = SystemHints("C052-0E64", "FAT32", 4_000_000_000)


class FakeProbe:
    def __init__(self, *volumes: ProbedVolume) -> None:
        self.volumes = volumes

    def list_volumes(self) -> tuple[ProbedVolume, ...]:
        return self.volumes


def drive(
    root: Path,
    *,
    label: str = "KEY",
    kind: DriveType = DriveType.REMOVABLE,
    read_only: bool = False,
    hints: SystemHints = HINTS,
) -> ProbedVolume:
    root.mkdir(exist_ok=True)
    return ProbedVolume(str(root), label, kind, read_only, hints)


class Session:
    """One lab catalog, driven like the command line."""

    def __init__(self, catalog: sqlite3.Connection, protection_root: Path) -> None:
        self.catalog = catalog
        self.protection_root = protection_root
        self.answer = "YES"
        self.output = ""
        self.now = datetime(2026, 12, 8, tzinfo=UTC)

    def __call__(self, *argv: str, probe: FakeProbe) -> int:
        out = io.StringIO()
        lab = Lab(
            probe,
            self.catalog,
            out,
            lambda _: self.answer,
            lambda: self.now,
            self.protection_root,
            self.protection_root.parent / "store",
        )
        code = run(lab, list(argv))
        self.output = out.getvalue()
        return code

    @property
    def registry(self) -> SqliteVolumeRegistry:
        return SqliteVolumeRegistry(self.catalog)


@pytest.fixture
def lab(tmp_path: Path) -> Iterator[Session]:
    catalog = open_catalog(tmp_path / "lab.sqlite3", application_version="0.3.0")
    yield Session(catalog, tmp_path / "protection")
    catalog.close()


def test_full_cycle_enrol_delete_restore(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    assert lab("list", probe=probe) == OK
    assert "verdict: new_volume" in lab.output

    assert lab("enroll", key.mount_point, probe=probe) == OK
    identity = lab.output.rsplit(": ", 1)[1].strip()
    assert lab("list", probe=probe) == OK
    assert "verdict: recognized" in lab.output

    (tmp_path / "D" / ".syncforge" / "volume.json").unlink()
    assert lab("list", probe=probe) == OK
    assert "verdict: hints_match" in lab.output
    assert f"could be: {identity}" in lab.output

    assert lab("restore", key.mount_point, probe=probe) == OK
    assert f"Identity restored: {identity}" in lab.output
    assert lab("list", probe=probe) == OK
    assert f"identity: {identity}" in lab.output
    assert "writes allowed: yes" in lab.output

    assert lab("history", key.mount_point, probe=probe) == OK
    assert "enrolled" in lab.output and "identity_restored" in lab.output


def test_adopt_a_drive_prepared_elsewhere(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    other_path = tmp_path / "other.sqlite3"
    other = open_catalog(other_path, application_version="0.3.0")
    Session(other, tmp_path / "protection")("enroll", key.mount_point, probe=FakeProbe(key))
    other.close()

    assert lab("list", probe=FakeProbe(key)) == OK
    assert "verdict: unknown_manifest" in lab.output
    lab.answer = "no"
    assert lab("adopt", key.mount_point, probe=FakeProbe(key)) == FAILED
    assert lab.registry.known_volumes() == ()
    lab.answer = "YES"
    assert lab("adopt", key.mount_point, probe=FakeProbe(key)) == OK
    assert lab("list", probe=FakeProbe(key)) == OK
    assert "verdict: recognized" in lab.output


def test_adopt_refuses_a_manifest_copied_from_another_drive(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    other = open_catalog(tmp_path / "other.sqlite3", application_version="0.3.0")
    Session(other, tmp_path / "protection")("enroll", key.mount_point, probe=FakeProbe(key))
    other.close()
    copy = drive(tmp_path / "D", hints=SystemHints("9999-0000", "FAT32", 4_000_000_000))
    assert lab("adopt", copy.mount_point, probe=FakeProbe(copy)) == FAILED
    assert "copied from another drive" in lab.output
    assert lab.registry.known_volumes() == ()


def test_label_and_letter_changes_are_recorded(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    lab("enroll", key.mount_point, probe=FakeProbe(key))
    renamed = ProbedVolume(key.mount_point, "IAMRENAMED", DriveType.REMOVABLE, False, HINTS)
    lab("list", probe=FakeProbe(renamed))
    (record,) = lab.registry.all_records()
    kinds = [event.kind for event in lab.registry.events(record.volume_id)]
    assert kinds == [VolumeEventKind.ENROLLED, VolumeEventKind.LABEL_CHANGED]


def test_confirmation_must_be_typed_exactly(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    lab.answer = "yes"
    assert lab("enroll", key.mount_point, probe=FakeProbe(key)) == FAILED
    assert "Nothing was changed" in lab.output
    assert not (tmp_path / "D" / ".syncforge").exists()
    assert lab.registry.known_volumes() == ()


def test_refusals(lab: Session, tmp_path: Path) -> None:
    fixed = drive(tmp_path / "C", kind=DriveType.FIXED)
    assert lab("enroll", fixed.mount_point, probe=FakeProbe(fixed)) == REFUSED
    locked = drive(tmp_path / "F", read_only=True)
    assert lab("enroll", locked.mount_point, probe=FakeProbe(locked)) == REFUSED
    assert lab("enroll", "Z:", probe=FakeProbe()) == REFUSED
    blank = drive(tmp_path / "G")
    assert lab("restore", blank.mount_point, probe=FakeProbe(blank)) == REFUSED
    assert "Nothing to restore" in lab.output
    assert lab("adopt", blank.mount_point, probe=FakeProbe(blank)) == REFUSED
    assert lab("history", blank.mount_point, probe=FakeProbe(blank)) == REFUSED


def test_second_enrolment_is_refused(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    assert lab("enroll", key.mount_point, probe=FakeProbe(key)) == OK
    assert lab("enroll", key.mount_point, probe=FakeProbe(key)) == FAILED
    assert "already has" in lab.output
    assert len(lab.registry.known_volumes()) == 1


def test_damaged_manifest_blocks_writes(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    lab("enroll", key.mount_point, probe=FakeProbe(key))
    (tmp_path / "D" / ".syncforge" / "volume.json").write_text("{}", encoding="utf-8")
    lab("list", probe=FakeProbe(key))
    assert "verdict: corrupted" in lab.output
    assert "writes allowed: no" in lab.output
    assert lab("restore", key.mount_point, probe=FakeProbe(key)) == REFUSED


def test_scan_commands(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    assert lab("scan", key.mount_point, probe=probe) == REFUSED
    assert "not recognised" in lab.output
    lab("enroll", key.mount_point, probe=probe)
    (tmp_path / "D" / "Photos").mkdir()
    (tmp_path / "D" / "Photos" / "a.jpg").write_bytes(b"photo")
    (tmp_path / "D" / "notes.txt").write_bytes(b"notes")
    assert lab("scan", key.mount_point, probe=probe) == OK
    assert "Scan completed. new: 2." in lab.output
    assert ".syncforge" not in lab.output
    (tmp_path / "D" / "Photos" / "a.jpg").rename(tmp_path / "D" / "a.jpg")
    (tmp_path / "D" / "notes.txt").unlink()
    assert lab("scan", key.mount_point, probe=probe) == OK
    assert "moved      a.jpg (from Photos/a.jpg)" in lab.output
    assert "missing    notes.txt" in lab.output


def test_backup_command(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    documents = tmp_path / "Documents"
    (documents / "Docs").mkdir(parents=True)
    (documents / "Docs" / "notes.txt").write_bytes(b"first")
    assert lab("backup", str(documents), key.mount_point, probe=probe) == REFUSED
    assert "not recognised" in lab.output
    lab("enroll", key.mount_point, probe=probe)

    lab.answer = "no"
    assert lab("backup", str(documents), key.mount_point, probe=probe) == FAILED
    lab.answer = "YES"
    assert lab("backup", str(documents), key.mount_point, probe=probe) == OK
    assert "Backup completed. copied: 1." in lab.output
    copy = tmp_path / "D" / "SyncForge Backups" / "Documents" / "Docs" / "notes.txt"
    assert copy.read_bytes() == b"first"

    lab.answer = "unused: no confirmation the second time"
    assert lab("backup", str(documents), key.mount_point, probe=probe) == OK
    assert "unchanged: 1" in lab.output
    (documents / "Docs" / "notes.txt").write_bytes(b"second version")
    assert lab("backup", str(documents), key.mount_point, probe=probe) == OK
    assert "copied: 1" in lab.output
    versions = tmp_path / "D" / "SyncForge Backups" / "Documents" / "SyncForge Versions" / "Docs"
    assert [f.read_bytes() for f in versions.iterdir()] == [b"first"]


def test_backup_refusals(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    lab("enroll", key.mount_point, probe=probe)
    assert lab("backup", str(tmp_path / "nowhere"), key.mount_point, probe=probe) == REFUSED
    inside = tmp_path / "D" / "folder"
    inside.mkdir()
    assert lab("backup", str(inside), key.mount_point, probe=probe) == REFUSED
    assert "on the destination drive" in lab.output


def test_versions_protect_and_cleanup(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    lab("enroll", key.mount_point, probe=probe)
    source = tmp_path / "Docs"
    source.mkdir()
    report = source / "report.txt"
    for hour, text in enumerate((b"version 1", b"version 2", b"version 3")):
        lab.now = datetime(2026, 12, 8, 10 + hour, tzinfo=UTC)
        report.write_bytes(text)
        assert lab("backup", str(source), key.mount_point, probe=probe) == OK
    assert lab("versions", "Docs", "report.txt", probe=probe) == OK
    lines = lab.output.splitlines()
    assert len(lines) == 3
    assert "recent" in lines[0]
    assert "current" in lines[2]

    assert lab("versions", "Nope", "report.txt", probe=probe) == REFUSED
    assert "backups: Docs" in lab.output
    assert lab("versions", "Docs", "other.txt", probe=probe) == REFUSED
    assert lab("protect", "Docs", "report.txt", "9", probe=probe) == REFUSED
    assert lab("protect", "Docs", "report.txt", "1", probe=probe) == OK
    assert "Version 1 protected." in lab.output
    assert lab("versions", "Docs", "report.txt", probe=probe) == OK
    assert "protected" in lab.output.splitlines()[0]

    assert lab("cleanup", key.mount_point, probe=probe) == OK
    assert "Nothing to delete" in lab.output
    lab.answer = "no"
    assert lab("cleanup", key.mount_point, "--as-of", "2026-12-20", probe=probe) == FAILED
    assert "as if today were 2026-12-20" in lab.output
    versions = tmp_path / "D" / "SyncForge Backups" / "Docs" / "SyncForge Versions"
    assert len(list(versions.iterdir())) == 2
    lab.answer = "YES"
    assert lab("cleanup", key.mount_point, "--as-of", "2026-12-20", probe=probe) == OK
    assert "Deleted 1 old version(s)" in lab.output
    assert [f.read_bytes() for f in versions.iterdir()] == [b"version 1"]
    assert (tmp_path / "D" / "SyncForge Backups" / "Docs" / "report.txt").read_bytes() == (
        b"version 3"
    )

    assert lab("unprotect", "Docs", "report.txt", "1", probe=probe) == OK
    lab.now += timedelta(days=1)
    assert lab("cleanup", key.mount_point, "--as-of", "2028-01-01", probe=probe) == OK
    assert list(versions.iterdir()) == []
    assert lab("versions", "Docs", "report.txt", probe=probe) == OK
    assert len(lab.output.splitlines()) == 1


def test_cleanup_refusals(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    assert lab("cleanup", key.mount_point, probe=probe) == REFUSED
    assert "not recognised" in lab.output
    fixed = drive(tmp_path / "C", kind=DriveType.FIXED)
    assert lab("cleanup", fixed.mount_point, probe=FakeProbe(fixed)) == REFUSED


def test_mirror_command(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    lab("enroll", key.mount_point, probe=probe)
    source = tmp_path / "Work"
    source.mkdir()
    (source / "a.txt").write_bytes(b"alpha")
    (source / "b.txt").write_bytes(b"beta")
    lab.answer = "no"
    assert lab("mirror", str(source), key.mount_point, probe=probe) == FAILED
    assert "Plan: 2 new" in lab.output
    lab.answer = "YES"
    assert lab("mirror", str(source), key.mount_point, probe=probe) == OK
    assert "Mirror completed. copied: 2." in lab.output
    base = tmp_path / "D" / "SyncForge Mirrors" / "Work"

    (source / "a.txt").rename(source / "renamed.txt")
    (source / "b.txt").unlink()
    lab.answer = "no"
    assert lab("mirror", str(source), key.mount_point, probe=probe) == OK
    assert "1 moved or renamed, 1 deleted from the computer" in lab.output
    assert "move       a.txt -> renamed.txt" in lab.output
    assert "stay in the mirror" in lab.output
    assert (base / "renamed.txt").read_bytes() == b"alpha"
    assert (base / "b.txt").read_bytes() == b"beta"

    lab.answer = "YES"
    assert lab("mirror", str(source), key.mount_point, probe=probe) == OK
    assert "trashed" in lab.output
    assert not (base / "b.txt").exists()
    assert [f.read_bytes() for f in (base / "SyncForge Trash").iterdir()] == [b"beta"]
    assert lab("mirror", str(source), key.mount_point, probe=probe) == OK
    assert "Plan: 0 new, 0 modified, 0 moved or renamed, 0 deleted" in lab.output


def test_mirror_and_backup_names_do_not_mix(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    lab("enroll", key.mount_point, probe=probe)
    source = tmp_path / "Work"
    source.mkdir()
    (source / "a.txt").write_bytes(b"alpha")
    assert lab("backup", str(source), key.mount_point, probe=probe) == OK
    assert lab("mirror", str(source), key.mount_point, probe=probe) == OK
    assert (tmp_path / "D" / "SyncForge Backups" / "Work" / "a.txt").is_file()
    assert (tmp_path / "D" / "SyncForge Mirrors" / "Work" / "a.txt").is_file()


def test_restore_files_command(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    lab("enroll", key.mount_point, probe=probe)
    source = tmp_path / "Docs"
    (source / "Sub").mkdir(parents=True)
    (source / "a.txt").write_bytes(b"version 1")
    (source / "Sub" / "b.txt").write_bytes(b"beta")
    lab("backup", str(source), key.mount_point, probe=probe)
    lab.now += timedelta(minutes=1)
    (source / "a.txt").write_bytes(b"version 2!")
    lab("backup", str(source), key.mount_point, probe=probe)

    (source / "Sub" / "b.txt").unlink()
    lab.answer = "no"
    assert lab("restore-files", "Docs", probe=probe) == FAILED
    assert "1 to create, 0 to replace" in lab.output
    assert not (source / "Sub" / "b.txt").exists()
    lab.answer = "YES"
    assert lab("restore-files", "Docs", probe=probe) == OK
    assert "Restore completed. identical: 1, restored: 1." in lab.output
    assert (source / "Sub" / "b.txt").read_bytes() == b"beta"

    assert lab("restore-files", "Docs", "a.txt", "--version", "1", probe=probe) == OK
    assert (source / "a.txt").read_bytes() == b"version 1"
    assert "Previous versions of replaced files are kept in:" in lab.output
    (kept,) = (tmp_path / "protection").rglob("a.txt")
    assert kept.read_bytes() == b"version 2!"

    elsewhere = tmp_path / "Elsewhere"
    elsewhere.mkdir()
    assert lab("restore-files", "Docs", "Sub", "--to", str(elsewhere), probe=probe) == OK
    assert (elsewhere / "Sub" / "b.txt").read_bytes() == b"beta"


def test_restore_files_refusals(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    lab("enroll", key.mount_point, probe=probe)
    source = tmp_path / "Docs"
    source.mkdir()
    (source / "a.txt").write_bytes(b"alpha")
    lab("backup", str(source), key.mount_point, probe=probe)
    assert lab("restore-files", "Nope", probe=probe) == REFUSED
    assert lab("restore-files", "Docs", "missing.txt", probe=probe) == REFUSED
    assert lab("restore-files", "Docs", "a.txt", "--version", "5", probe=probe) == REFUSED
    assert lab("restore-files", "Docs", "--to", str(tmp_path / "nowhere"), probe=probe) == REFUSED
    assert lab("restore-files", "Docs", probe=FakeProbe()) == REFUSED
    assert "Connect the drive" in lab.output
    (source / "a.txt").unlink()
    source.rmdir()
    assert lab("restore-files", "Docs", probe=probe) == REFUSED
    assert "never recreated" in lab.output


def test_recovery_files_and_deleted_files_of_a_mirror(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    lab("enroll", key.mount_point, probe=probe)
    source = tmp_path / "Work"
    source.mkdir()
    (source / "a.txt").write_bytes(b"alpha")
    (source / "b.txt").write_bytes(b"beta")
    assert lab("mirror", str(source), key.mount_point, probe=probe) == OK
    assert lab.output.rstrip().endswith(
        "Recovery files updated on the drive (.syncforge\\recovery)."
    )
    manifest = tmp_path / "D" / ".syncforge" / "recovery" / "recovery-manifest.json"
    assert '"name": "Work mirror"' in manifest.read_text(encoding="utf-8")

    (source / "b.txt").unlink()
    assert lab("mirror", str(source), key.mount_point, probe=probe) == OK
    assert '"kind": "trash"' in manifest.read_text(encoding="utf-8")
    assert lab("restore-files", "Work mirror", "--deleted", probe=probe) == OK
    assert "1 to create" in lab.output
    assert (source / "b.txt").read_bytes() == b"beta"
    assert lab("restore-files", "Work mirror", "--deleted", "--version", "1", probe=probe) == (
        REFUSED
    )


def test_verify_finds_a_damaged_copy_and_the_next_backup_repairs(
    lab: Session, tmp_path: Path
) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    lab("enroll", key.mount_point, probe=probe)
    source = tmp_path / "Docs"
    source.mkdir()
    (source / "a.txt").write_bytes(b"alpha")
    assert lab("backup", str(source), key.mount_point, probe=probe) == OK
    assert lab("verify", key.mount_point, probe=probe) == OK
    assert "1 copies verified, 0 damaged, 0 missing" in lab.output
    copy = tmp_path / "D" / "SyncForge Backups" / "Docs" / "a.txt"
    copy.write_bytes(b"ALPHA")
    assert lab("verify", key.mount_point, probe=probe) == FAILED
    assert "damaged  SyncForge Backups/Docs/a.txt" in lab.output
    assert "Nothing was deleted" in lab.output
    assert lab("backup", str(source), key.mount_point, probe=probe) == OK
    assert copy.read_bytes() == b"alpha"


def test_automatic_tasks(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    lab("enroll", key.mount_point, probe=probe)
    work = tmp_path / "Work"
    work.mkdir()
    (work / "a.txt").write_bytes(b"alpha")
    (work / "b.txt").write_bytes(b"beta")
    assert lab("mirror", str(work), key.mount_point, probe=probe) == OK
    assert lab("schedule-backup", "Nope", probe=probe) == REFUSED
    assert lab("schedule-backup", "Work mirror", "--every", "30m", probe=probe) == REFUSED
    assert lab("schedule-backup", "Work mirror", probe=probe) == OK
    assert "Task 1: mirror 'Work mirror' every 1d." in lab.output
    assert lab("schedule-backup", "Work mirror", probe=probe) == REFUSED
    assert lab("schedule-verify", key.mount_point, probe=probe) == OK
    assert "Task 2: check of drive KEY every 7d." in lab.output

    # first pass: both never ran, both run; nothing is asked
    lab.answer = "should never be read"
    (work / "c.txt").write_bytes(b"gamma")
    (work / "b.txt").unlink()
    assert lab("run-due", probe=probe) == OK
    assert "-- mirror 'Work mirror'" in lab.output
    assert "1 file(s) were deleted from the computer: their copies stay" in lab.output
    assert (tmp_path / "D" / "SyncForge Mirrors" / "Work" / "b.txt").exists()
    assert (tmp_path / "D" / "SyncForge Mirrors" / "Work" / "c.txt").exists()
    assert "-- check of drive KEY" in lab.output
    assert lab("run-due", probe=probe) == OK
    assert "Nothing is due." in lab.output

    # a day later the mirror is due again, the check is not; then the drive is away
    lab.now += timedelta(days=1)
    assert lab("run-due", probe=FakeProbe()) == OK
    assert "due, but its drive is not connected" in lab.output
    # three days later with the drive back: missed runs are reported, run once
    lab.now += timedelta(days=3)
    assert lab("run-due", probe=probe) == OK
    assert "3 run(s) missed" in lab.output
    assert "check of drive KEY" not in lab.output

    assert lab("schedules", probe=probe) == OK
    assert "1. mirror 'Work mirror' every 1d: last done 2026-12-12 00:00 UTC" in lab.output
    assert "2 automatic task(s)." in lab.output
    assert lab("unschedule", "2", probe=probe) == OK
    assert lab("unschedule", "2", probe=probe) == REFUSED


def test_failed_automatic_backup_is_tried_again(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    lab("enroll", key.mount_point, probe=probe)
    source = tmp_path / "Docs"
    source.mkdir()
    (source / "a.txt").write_bytes(b"alpha")
    lab("backup", str(source), key.mount_point, probe=probe)
    lab("schedule-backup", "Docs", probe=probe)
    (source / "a.txt").unlink()
    source.rmdir()
    assert lab("run-due", probe=probe) == FAILED
    lab.now += timedelta(hours=6)
    assert lab("run-due", probe=probe) == FAILED
    assert "-- backup 'Docs'" in lab.output


def test_run_lock(tmp_path: Path) -> None:
    now = datetime(2026, 12, 8, tzinfo=UTC)
    first = take_run_lock(tmp_path, now)
    assert first is not None
    assert take_run_lock(tmp_path, now) is None
    assert take_run_lock(tmp_path, now + timedelta(days=30)) is not None


def test_two_way_sync_from_the_lab(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    lab("enroll", key.mount_point, probe=probe)
    work = tmp_path / "Work"
    work.mkdir()
    (work / "a.txt").write_bytes(b"alpha")
    (work / "b.txt").write_bytes(b"beta")
    synced = tmp_path / "D" / "SyncForge Sync" / "Work"

    lab.answer = "no"
    assert lab("sync", str(work), key.mount_point, probe=probe) == FAILED
    assert not synced.exists()
    lab.answer = "YES"
    assert lab("sync", str(work), key.mount_point, probe=probe) == OK
    assert "Plan: 2 to the drive, 0 to the computer" in lab.output
    assert "0 moved or renamed, 0 damaged drive copy(ies) to repair." in lab.output
    assert (synced / "a.txt").read_bytes() == b"alpha"

    # changed on the drive (another computer), deleted on this computer
    (synced / "a.txt").write_bytes(b"alpha from elsewhere")
    (work / "b.txt").unlink()
    lab.answer = "no"
    assert lab("sync", str(work), key.mount_point, probe=probe) == OK
    assert (work / "a.txt").read_bytes() == b"alpha from elsewhere"
    assert "deleted on the computer: b.txt" in lab.output
    assert (synced / "b.txt").exists()
    saved = list((tmp_path / "store" / "Sync versions" / "Work sync").iterdir())
    assert [f.read_bytes() for f in saved] == [b"alpha"]
    lab.answer = "YES"
    assert lab("sync", str(work), key.mount_point, probe=probe) == OK
    assert not (synced / "b.txt").exists()
    assert len(list((synced / "SyncForge Trash").iterdir())) == 1

    # a conflict, listed then resolved by keeping both
    (work / "a.txt").write_bytes(b"computer")
    (synced / "a.txt").write_bytes(b"drive!")
    assert lab("sync", str(work), key.mount_point, probe=probe) == OK
    assert "1 conflict(s) waiting" in lab.output
    assert lab("conflicts", "Work sync", probe=probe) == OK
    assert "a.txt" in lab.output
    assert "1 conflict(s)." in lab.output
    assert lab("resolve", "Work sync", "a.txt", "--keep", "both", probe=probe) == OK
    assert "a (key 2026-12-08).txt" in lab.output
    assert (work / "a (key 2026-12-08).txt").read_bytes() == b"drive!"
    assert (synced / "a.txt").read_bytes() == b"computer"
    assert lab("resolve", "Work sync", "a.txt", "--keep", "pc", probe=probe) == REFUSED


def test_automatic_sync_never_deletes(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    lab("enroll", key.mount_point, probe=probe)
    work = tmp_path / "Work"
    work.mkdir()
    (work / "a.txt").write_bytes(b"alpha")
    (work / "b.txt").write_bytes(b"beta")
    lab("sync", str(work), key.mount_point, probe=probe)
    assert lab("schedule-backup", "Work sync", "--every", "6h", probe=probe) == OK
    assert "synchronisation 'Work sync' every 6h" in lab.output
    synced = tmp_path / "D" / "SyncForge Sync" / "Work"
    (work / "b.txt").unlink()
    (synced / "c.txt").write_bytes(b"gamma")
    lab.answer = "YES"  # never read by an automatic run
    lab.now += timedelta(hours=7)
    assert lab("run-due", probe=probe) == OK
    assert "1 deletion(s) to confirm" in lab.output
    assert (synced / "b.txt").exists()
    assert (work / "c.txt").read_bytes() == b"gamma"


def test_sync_pairs_in_verify_cleanup_and_recovery(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    lab("enroll", key.mount_point, probe=probe)
    work = tmp_path / "Work"
    work.mkdir()
    (work / "a.txt").write_bytes(b"alpha")
    lab("sync", str(work), key.mount_point, probe=probe)
    (work / "a.txt").write_bytes(b"alpha 2")
    assert lab("sync", str(work), key.mount_point, probe=probe) == OK
    synced = tmp_path / "D" / "SyncForge Sync" / "Work"

    manifest = tmp_path / "D" / ".syncforge" / "recovery" / "recovery-manifest.json"
    text = manifest.read_text(encoding="utf-8")
    assert '"policy": "two_way"' in text
    assert '"mtime_ns"' in text

    assert lab("verify", key.mount_point, probe=probe) == OK
    assert "Synchronisation 'Work sync': 2 files verified, 0 damaged, 0 missing" in lab.output

    # an edit made on the drive is not damage, for SyncForge nor for recover.py
    (synced / "a.txt").write_bytes(b"edited on the drive")
    assert lab("verify", key.mount_point, probe=probe) == OK
    assert "1 edited on the drive since the last synchronisation" in lab.output
    script = tmp_path / "D" / ".syncforge" / "recovery" / "recover.py"
    tool = subprocess.run(
        [sys.executable, "-I", str(script), "verify"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert tool.returncode == 0, tool.stdout + tool.stderr
    assert "1 edited since the last synchronisation" in tool.stdout
    out = tmp_path / "out"
    tool = subprocess.run(
        [sys.executable, "-I", str(script), "extract", "Work sync", str(out)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert tool.returncode == 0, tool.stdout + tool.stderr
    assert (out / "a.txt").read_bytes() == b"edited on the drive"

    # a year later, the rules allow deleting the old drive copy of a.txt
    assert lab("cleanup", key.mount_point, "--as-of", "2027-12-31", probe=probe) == OK
    assert "SyncForge Sync/Work/SyncForge Versions/a.syncforge-v" in lab.output
    assert "Deleted 1 old version(s)" in lab.output
    assert not list((synced / "SyncForge Versions").iterdir())
