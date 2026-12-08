"""The Supports page read from a real lab catalog and connected drives."""

from datetime import timedelta
from pathlib import Path

import pytest
from tests.integration.lab_world import FakeProbe, Session, drive

from syncforge.application.drives import Connection
from syncforge.domain.enums import SetPolicy
from syncforge.domain.volumes import SystemHints
from syncforge.infrastructure.drives import load_drives
from syncforge.interfaces.cli.lab import OK

pytestmark = pytest.mark.integration


def test_a_recognised_drive_in_detail(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    docs = tmp_path / "Docs"
    docs.mkdir()
    (docs / "a.txt").write_text("alpha")
    assert lab("enroll", key.mount_point, probe=probe) == OK
    assert lab("backup", str(docs), key.mount_point, probe=probe) == OK
    lab.now += timedelta(days=1)
    (docs / "a.txt").write_text("alpha, second version")
    assert lab("backup", str(docs), key.mount_point, probe=probe) == OK
    assert lab("schedule-verify", key.mount_point, "--every", "7d", probe=probe) == OK
    assert lab("verify", key.mount_point, probe=probe) == OK

    view = load_drives(lab.catalog, probe, lab.now)

    (detail,) = view.drives
    record = detail.record
    assert record.connection is Connection.RECOGNISED
    assert record.mount_point == key.mount_point
    assert record.file_system == "FAT32"
    assert detail.max_file_bytes is not None
    assert record.check_every == timedelta(days=7)
    assert record.last_check is not None
    assert (record.last_check.verified, record.last_check.damaged) == (2, 0)
    (content,) = detail.contents
    assert (content.folder.name, content.folder.policy, content.files) == (
        "Docs",
        SetPolicy.VERSIONED,
        1,
    )
    assert content.bytes == len("alpha, second version")
    assert (detail.old_versions, detail.old_bytes) == (1, len("alpha"))
    assert detail.cleanup_copies == 0
    assert view.others == ()

    later = load_drives(lab.catalog, probe, lab.now + timedelta(days=400))
    assert (later.drives[0].cleanup_copies, later.drives[0].cleanup_bytes) == (1, len("alpha"))


def test_a_two_way_folder_is_part_of_the_contents(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    work = tmp_path / "Work"
    work.mkdir()
    (work / "notes.txt").write_text("one")
    (work / "todo.txt").write_text("two!")
    assert lab("enroll", key.mount_point, probe=probe) == OK
    assert lab("sync", str(work), key.mount_point, probe=probe) == OK

    (detail,) = load_drives(lab.catalog, probe, lab.now).drives
    (content,) = detail.contents
    assert (content.folder.name, content.folder.policy) == ("Work sync", SetPolicy.TWO_WAY)
    assert (content.files, content.bytes) == (2, 7)


def test_away_uncertain_and_other_drives(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    assert lab("enroll", key.mount_point, probe=FakeProbe(key)) == OK
    stranger = drive(tmp_path / "E", label="PHOTOS", hints=SystemHints("AAAA-BBBB", "exFAT", 10))

    away = load_drives(lab.catalog, FakeProbe(stranger), lab.now)
    assert away.drives[0].record.connection is Connection.AWAY
    assert away.drives[0].space is None
    assert [(o.mount_point, o.label) for o in away.others] == [(stranger.mount_point, "PHOTOS")]

    (tmp_path / "D" / ".syncforge" / "volume.json").unlink()  # identity no longer certain
    uncertain = load_drives(lab.catalog, FakeProbe(key), lab.now)
    assert uncertain.drives[0].record.connection is Connection.UNCERTAIN
    assert uncertain.drives[0].record.mount_point == key.mount_point
    assert uncertain.others == ()


def test_damaged_copies_are_listed(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    docs = tmp_path / "Docs"
    docs.mkdir()
    (docs / "a.txt").write_text("alpha")
    assert lab("enroll", key.mount_point, probe=probe) == OK
    assert lab("backup", str(docs), key.mount_point, probe=probe) == OK
    (tmp_path / "D" / "SyncForge Backups" / "Docs" / "a.txt").write_text("ALPHA")
    assert lab("verify", key.mount_point, probe=probe) != OK

    (detail,) = load_drives(lab.catalog, probe, lab.now).drives
    assert detail.record.problems == (("SyncForge Backups/Docs/a.txt", "suspect"),)
    assert detail.record.last_check is not None and detail.record.last_check.damaged == 1


def test_loading_writes_nothing(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    assert lab("enroll", key.mount_point, probe=probe) == OK
    before = sorted((p, p.stat().st_mtime_ns) for p in (tmp_path / "D").rglob("*"))
    changes = lab.catalog.total_changes
    load_drives(lab.catalog, probe, lab.now)
    assert sorted((p, p.stat().st_mtime_ns) for p in (tmp_path / "D").rglob("*")) == before
    assert lab.catalog.total_changes == changes
