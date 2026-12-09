"""The History page reads what the lab really did, from the catalog."""

from datetime import timedelta
from itertools import pairwise
from pathlib import Path

import pytest
from tests.integration.lab_world import FakeProbe, Session, drive

from syncforge.application.history import EventKind, Outcome, group_quiet, select
from syncforge.application.restore import requests_for
from syncforge.domain.paths import make_relative_path as p
from syncforge.domain.sync import SyncConflict
from syncforge.infrastructure.catalog.sync import SqliteSyncCatalog
from syncforge.infrastructure.history import History, NotFound
from syncforge.infrastructure.restoring import Restorer
from syncforge.interfaces.cli.lab import OK

pytestmark = pytest.mark.integration


@pytest.fixture
def story(lab: Session, tmp_path: Path) -> History:
    """A drive enrolled, backups (two that change nothing), a sync with a conflict
    resolved, a check, a restore and a clean-up."""
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    docs, work = tmp_path / "Documents", tmp_path / "Work"
    docs.mkdir()
    work.mkdir()
    (docs / "a.txt").write_text("first", encoding="utf-8")
    (docs / "b.txt").write_text("b", encoding="utf-8")
    (work / "notes.txt").write_text("notes", encoding="utf-8")

    def at(hours: int, *argv: str) -> None:
        lab.now = lab.now.replace(hour=0) + timedelta(hours=hours)
        assert lab(*argv, probe=probe) == OK, lab.output

    at(0, "enroll", key.mount_point)
    at(1, "backup", str(docs), key.mount_point)
    at(2, "backup", str(docs), key.mount_point)
    at(3, "backup", str(docs), key.mount_point)
    (docs / "a.txt").write_text("second!", encoding="utf-8")
    at(4, "backup", str(docs), key.mount_point)
    at(5, "sync", str(work), key.mount_point)
    (work / "notes.txt").write_text("from the computer", encoding="utf-8")
    (Path(key.mount_point) / "SyncForge Sync" / "Work" / "notes.txt").write_text(
        "from the drive", encoding="utf-8"
    )
    lab.now += timedelta(minutes=30)
    lab("sync", str(work), key.mount_point, probe=probe)
    at(6, "resolve", "Work sync", "notes.txt", "--keep", "both")
    at(7, "verify", key.mount_point)
    lab.now += timedelta(hours=1)
    service = Restorer(
        tmp_path / "lab.sqlite3", probe, protection_root=tmp_path / "p", clock=lambda: lab.now
    )
    files = service.files("Documents")
    target = tmp_path / "Restored"
    assert service.restore(
        service.prepare("Documents", requests_for(files, [f.path for f in files]), target)
    ).done
    at(9, "cleanup", key.mount_point, "--as-of", "2028-12-31")
    return History(tmp_path / "lab.sqlite3", clock=lambda: lab.now)


def test_everything_the_lab_did_is_there(story: History) -> None:
    events = story.events()
    kinds = [e.kind for e in reversed(events)]
    assert kinds.count(EventKind.BACKUP) == 4
    assert kinds.count(EventKind.SYNC) == 2
    for kind in (
        EventKind.DRIVE,
        EventKind.CONFLICT,
        EventKind.CHECK,
        EventKind.RESTORE,
        EventKind.CLEANUP,
    ):
        assert kind in kinds, kind
    assert kinds[0] is EventKind.DRIVE  # oldest first once reversed
    assert all(a.at >= b.at for a, b in pairwise(events))


def test_backups_count_their_files_and_quiet_runs_are_grouped(story: History) -> None:
    backups = select(story.events(), kind=EventKind.BACKUP)
    latest, quiet_2, quiet_1, first = backups
    assert first.count("copied") == 2 and first.subject == "Documents"
    assert quiet_1.quiet and quiet_2.quiet and not latest.quiet
    assert latest.count("copied") == 1 and latest.count("unchanged") == 1
    lines = group_quiet(backups)
    assert len(lines) == 3


def test_a_sync_run_with_a_conflict_and_its_decision(story: History) -> None:
    syncs = select(story.events(), kind=EventKind.SYNC)
    assert syncs[0].count("waiting") == 1 and syncs[0].outcome is Outcome.DONE
    assert syncs[1].count("to_key") == 1
    (decision,) = select(story.events(), kind=EventKind.CONFLICT)
    assert (decision.subject, decision.note, decision.detail) == ("Work sync", "notes.txt", "both")
    details = story.details(syncs[0].ref)
    assert [(d.path, d.what, d.done) for d in details.lines] == [("notes.txt", "conflict", False)]


def test_details_list_changes_and_count_the_rest(story: History) -> None:
    latest = select(story.events(), kind=EventKind.BACKUP)[0]
    details = story.details(latest.ref)
    assert [(d.path, d.what) for d in details.lines] == [("a.txt", "copied")]
    assert details.total == 1 and details.hidden_unchanged == 1
    (restore,) = select(story.events(), kind=EventKind.RESTORE)
    assert restore.count("restored") == 2
    (cleanup,) = select(story.events(), kind=EventKind.CLEANUP)
    assert cleanup.count("deleted") >= 1 and cleanup.subject == "KEY"
    assert story.details(cleanup.ref).total == cleanup.count("deleted")
    (check,) = select(story.events(), kind=EventKind.CHECK)
    assert check.count("verified") >= 1 and not check.has_problems


def test_since_keeps_only_the_recent_events(story: History, lab: Session) -> None:
    recent = story.events(since=lab.now - timedelta(hours=1, minutes=30))
    assert {e.kind for e in recent} <= {EventKind.RESTORE, EventKind.CLEANUP}
    assert story.events(since=lab.now + timedelta(days=1)) == []


def test_reading_changes_nothing(story: History, tmp_path: Path) -> None:
    catalog = tmp_path / "lab.sqlite3"
    before = catalog.read_bytes()
    story.events()
    for event in story.events():
        story.details(event.ref)
    assert catalog.read_bytes() == before


def test_saving_a_report(story: History, tmp_path: Path) -> None:
    saved = story.save_report(tmp_path / "rapport.txt", "Bonjour é")
    assert saved.read_text(encoding="utf-8") == "Bonjour é"
    with pytest.raises(NotFound):
        story.save_report(tmp_path, "x")


def test_a_conflict_that_went_away_by_itself_is_not_a_decision(
    story: History, lab: Session
) -> None:
    catalog = SqliteSyncCatalog(lab.catalog)
    pair = catalog.find_pair("Work sync")
    assert pair is not None
    lab.now += timedelta(minutes=5)
    catalog.open_conflict(pair.id, SyncConflict(p("other.txt"), "a" * 64, "b" * 64), at=lab.now)
    catalog.close_conflict(pair.id, p("other.txt"), None, at=lab.now)
    decisions = select(story.events(), kind=EventKind.CONFLICT)
    assert [d.note for d in decisions] == ["notes.txt"]
