"""The home screen's facts read from a real lab catalog and connected drives."""

from datetime import timedelta
from pathlib import Path

import pytest
from tests.integration.lab_world import FakeProbe, Session, drive

from syncforge.application.overview import AttentionKind, Protection
from syncforge.domain.enums import SetPolicy
from syncforge.infrastructure.overview import load_overview
from syncforge.interfaces.cli.lab import OK

pytestmark = pytest.mark.integration


def test_backups_pairs_drives_and_tasks(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    docs, work = tmp_path / "Docs", tmp_path / "Work"
    docs.mkdir()
    work.mkdir()
    (docs / "a.txt").write_text("alpha")
    (work / "notes.txt").write_text("one")
    assert lab("enroll", key.mount_point, probe=probe) == OK
    assert lab("backup", str(docs), key.mount_point, probe=probe) == OK
    assert lab("sync", str(work), key.mount_point, probe=probe) == OK
    assert lab("schedule-backup", "Docs", "--every", "6h", probe=probe) == OK
    assert lab("verify", key.mount_point, probe=probe) == OK
    # A conflict: both sides change the same file differently.
    (work / "notes.txt").write_text("computer")
    (tmp_path / "D" / "SyncForge Sync" / "Work" / "notes.txt").write_text("drive!")
    assert lab("sync", str(work), key.mount_point, probe=probe) == OK

    overview = load_overview(lab.catalog, probe, lab.now)

    names = {f.name: f for f in overview.folders}
    assert names["Docs"].policy is SetPolicy.VERSIONED
    assert names["Docs"].last_result == "completed"
    assert names["Docs"].automatic_every == timedelta(hours=6)
    assert names["Work sync"].policy is SetPolicy.TWO_WAY
    assert names["Work sync"].open_conflicts == 1
    assert names["Work sync"].last_done_at is not None
    (status,) = overview.drives
    assert status.facts.mount_point == key.mount_point
    assert status.facts.free_bytes is not None
    assert status.facts.last_verified_at == lab.now
    assert overview.protection is Protection.ATTENTION
    assert [item.kind for item in overview.attention] == [AttentionKind.CONFLICT]
    assert overview.next_automatic_run == lab.now  # never run yet: due now


def test_an_unplugged_drive_is_shown_as_away(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    assert lab("enroll", key.mount_point, probe=FakeProbe(key)) == OK
    overview = load_overview(lab.catalog, FakeProbe(), lab.now)
    (status,) = overview.drives
    assert status.facts.mount_point is None
    assert not status.facts.recognised
    assert overview.protection is Protection.NOTHING


def test_loading_writes_nothing_on_the_drive(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    assert lab("enroll", key.mount_point, probe=probe) == OK
    before = sorted((p, p.stat().st_mtime_ns) for p in (tmp_path / "D").rglob("*"))
    load_overview(lab.catalog, probe, lab.now)
    after = sorted((p, p.stat().st_mtime_ns) for p in (tmp_path / "D").rglob("*"))
    assert before == after


def test_an_uncertain_drive_is_connected_but_not_recognised(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    assert lab("enroll", key.mount_point, probe=FakeProbe(key)) == OK
    (tmp_path / "D" / ".syncforge" / "volume.json").unlink()
    (status,) = load_overview(lab.catalog, FakeProbe(key), lab.now).drives
    assert status.facts.mount_point == key.mount_point
    assert not status.facts.recognised
