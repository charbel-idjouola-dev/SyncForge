"""Rapports: the person's decisions and the summary of a period (milestone 09 p)."""

import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest
from tests.integration.lab_world import FakeProbe, Session, drive
from tests.integration.test_automation import FakeScheduler, FakeStartup, automation
from tests.integration.test_decisions import decisions, p
from tests.integration.test_drive_care import World, aged, backup_copy

from syncforge.application.first_run import Progress, StopRequest
from syncforge.application.history import Period
from syncforge.application.protected import Level
from syncforge.application.reports import DecisionKind, technical
from syncforge.domain.enums import ConflictChoice
from syncforge.domain.identifiers import BackupSetId
from syncforge.domain.retention import RetentionPolicy, StoredVersion
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import open_catalog
from syncforge.infrastructure.catalog.decision_log import SqliteDecisionLog
from syncforge.infrastructure.catalog.exclusions import SqliteExclusions
from syncforge.infrastructure.catalog.retention import SqliteRetentionCatalog
from syncforge.infrastructure.catalog.schema import LATEST_SCHEMA_VERSION
from syncforge.infrastructure.reports import Reports
from syncforge.infrastructure.versions import Versions
from syncforge.interfaces.cli.lab import OK

pytestmark = pytest.mark.integration


@pytest.fixture
def conflict(lab: Session, tmp_path: Path) -> FakeProbe:
    """A two-way folder ``Work`` with a conflict on notes.txt (as in the decisions tests)."""
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    work = tmp_path / "Work"
    work.mkdir()
    (work / "notes.txt").write_text("one")
    assert lab("enroll", key.mount_point, probe=probe) == OK
    assert lab("sync", str(work), key.mount_point, probe=probe) == OK
    (work / "notes.txt").write_text("computer")
    (tmp_path / "D" / "SyncForge Sync" / "Work" / "notes.txt").write_text("drive!")
    assert lab("sync", str(work), key.mount_point, probe=probe) == OK
    return probe


def kinds(world: World) -> list[DecisionKind]:
    return [
        d.kind for d in reversed(Reports(world.catalog_path, world.probe).decisions(Period.ALL))
    ]


def test_each_decision_of_the_person_is_recorded(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.protections.add_rule("Documents", "*.tmp")
    world.protections.add_rule("Documents", "*.tmp")  # twice: one decision
    world.protections.remove_rule("Documents", "*.tmp")
    world.protections.remove_rule("Documents", "*.tmp")  # not there any more: none
    world.protections.stop_following("Documents")
    world.protections.resume("Documents")
    world.care.rename(world.volume_id, "Clé bleue")
    world.care.set_check_every(world.volume_id, timedelta(days=7))
    settings = automation(world, FakeScheduler(), FakeStartup())
    settings.switch_on()
    settings.set_frequency("Documents", timedelta(hours=6))
    settings.set_policy(RetentionPolicy(timedelta(days=3), timedelta(days=10), timedelta.max))
    settings.set_startup(True)
    settings.switch_off()
    assert kinds(world) == [
        DecisionKind.RULE_ADDED,
        DecisionKind.RULE_REMOVED,
        DecisionKind.STOPPED,
        DecisionKind.RESUMED,
        DecisionKind.DRIVE_RENAMED,
        DecisionKind.CHECK_FREQUENCY,
        DecisionKind.AUTOMATIC_ON,
        DecisionKind.FREQUENCY,
        DecisionKind.RETENTION,
        DecisionKind.STARTUP,
        DecisionKind.AUTOMATIC_OFF,
    ]
    log = {d.kind: d for d in Reports(world.catalog_path, world.probe).decisions(Period.ALL)}
    assert log[DecisionKind.RULE_ADDED].detail == "*.tmp"
    assert (log[DecisionKind.DRIVE_RENAMED].subject, log[DecisionKind.DRIVE_RENAMED].detail) == (
        "KEY",
        "Clé bleue",
    )
    assert log[DecisionKind.FREQUENCY].detail == "6h"
    assert log[DecisionKind.CHECK_FREQUENCY].detail == "168h"
    assert log[DecisionKind.RETENTION].detail == "3d 10d forever"
    assert log[DecisionKind.STARTUP].detail == "on"


def test_protecting_and_cleaning_up_are_recorded(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    aged(world, versions=3)
    versions = Versions(world.catalog_path, world.probe, open_folder=tmp_path / "opened")
    history = versions.history(str(world.docs), "lettre.txt")
    old = history.versions[-1]
    versions.set_protected(old, True)
    versions.set_protected(versions.history(str(world.docs), "lettre.txt").versions[-1], True)
    versions.set_protected(old, False)
    preview = world.care.cleanup_preview(world.volume_id)
    world.care.cleanup(world.volume_id, [line.copy_id for line in preview.lines])
    found = Reports(world.catalog_path, world.probe).decisions(Period.ALL)
    protect = [d for d in found if d.kind is DecisionKind.PROTECT]
    assert len(protect) == 1  # protecting it again changed nothing
    assert protect[0].detail == "lettre.txt" and protect[0].about_at == old.saved_at
    assert [d.kind for d in found].count(DecisionKind.UNPROTECT) == 1
    (cleanup,) = [d for d in found if d.kind is DecisionKind.CLEANUP]
    assert cleanup.subject == "KEY" and int(cleanup.detail or 0) == len(preview.lines)


def test_conflicts_and_deletions_are_recorded(
    lab: Session, tmp_path: Path, conflict: FakeProbe
) -> None:
    service = decisions(lab, tmp_path, conflict)
    assert service.resolve("Work sync", p("notes.txt"), ConflictChoice.PC).done
    log = SqliteDecisionLog(lab.catalog).since(None)
    assert [(d.kind, d.subject, d.detail) for d in log] == [
        (DecisionKind.CONFLICT, "Work sync", "notes.txt\tpc")
    ]


def test_deletions_confirmed_are_recorded(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    photos = tmp_path / "Photos"
    photos.mkdir()
    for name in ("a.jpg", "b.jpg"):
        (photos / name).write_text(name)
    assert lab("enroll", key.mount_point, probe=probe) == OK
    assert lab("mirror", str(photos), key.mount_point, probe=probe) == OK
    (photos / "a.jpg").unlink()
    (photos / "b.jpg").unlink()
    service = decisions(lab, tmp_path, probe)
    proposal = service.find_deletions("Photos mirror")
    assert service.apply(proposal, [p("a.jpg")]).done
    (logged,) = SqliteDecisionLog(lab.catalog).since(None)
    assert (logged.kind, logged.subject, logged.detail) == (
        DecisionKind.DELETIONS,
        "Photos mirror",
        "1/2",
    )


def test_the_journal_cannot_be_changed(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.protections.stop_following("Documents")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        lab.catalog.execute("DELETE FROM decision_log")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        lab.catalog.execute("UPDATE decision_log SET subject = 'x'")


def test_decisions_known_before_v14_are_copied_in(lab: Session, tmp_path: Path) -> None:
    """A catalog of 0.24 (v13): the same tables, without the journal."""
    world = World(tmp_path, lab)
    aged(world, versions=2)
    SqliteExclusions(lab.catalog).add(_sets(lab)[0], "*.bak", at=lab.now)
    (version,) = [v for v in _versions(world) if not v.current][:1]
    SqliteRetentionCatalog(lab.catalog).protect(version.version_id, at=lab.now, note=None)
    world.protections.stop_following("Documents")
    world.care.rename(world.volume_id, "Clé bleue")
    old = tmp_path / "old.sqlite3"
    copy = sqlite3.connect(old)
    lab.catalog.backup(copy)
    for statement in (
        "DROP TRIGGER decision_log_no_update",
        "DROP TRIGGER decision_log_no_delete",
        "DROP TABLE decision_log",
        f"PRAGMA user_version = {LATEST_SCHEMA_VERSION - 1}",
    ):
        copy.execute(statement)
    copy.commit()
    copy.close()
    migrated = open_catalog(old, application_version="0.25.0")
    found = SqliteDecisionLog(migrated).since(None)
    migrated.close()
    assert sorted((str(d.kind), d.subject, d.detail) for d in found) == [
        ("drive_renamed", "Clé bleue", "Clé bleue"),  # the old name was not kept
        ("protect", "Documents", "lettre.txt"),
        ("rule_added", "Documents", "*.bak"),
        ("stopped", "Documents", None),
    ]


def _sets(lab: Session) -> list[BackupSetId]:
    return [s.id for s in SqliteBackupCatalog(lab.catalog).list_sets()]


def _versions(world: World) -> list[StoredVersion]:
    return SqliteRetentionCatalog(world.lab.catalog).stored_versions(world.volume_id)


def test_the_summary_of_a_period(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    lab.now += timedelta(hours=1)
    (world.docs / "lettre.txt").write_text("bonjour, encore", encoding="utf-8")
    (world.docs / "nouveau.txt").write_text("neuf", encoding="utf-8")
    world.copy()
    backup_copy(world, "nouveau.txt").write_text("NEUF", encoding="utf-8")
    world.care.verify(world.volume_id, Progress(), StopRequest())
    world.protections.add_rule("Documents", "*.tmp")
    report = Reports(world.catalog_path, world.probe, clock=world.clock).summary(Period.MONTH)
    assert report.files(Level.SINGLE) == 2 and report.files(Level.DAMAGED) == 1
    (folder,) = report.folders
    assert (folder.name, folder.runs, folder.copied) == ("Documents", 2, 4)
    (key,) = report.drives
    assert (key.label, key.checks, key.damaged, key.connected) == ("KEY", 1, 1, True)
    assert [e.kind for e in report.problems] == ["check"]
    assert [d.kind for d in report.decisions] == [DecisionKind.RULE_ADDED]
    data = technical(report)
    assert '"protection"' in data and '"rule_added"' in data
    lab.now += timedelta(days=40)
    later = Reports(world.catalog_path, world.probe, clock=world.clock).summary(Period.MONTH)
    assert later.folders == () and later.decisions == () and later.files(Level.SINGLE) == 2


def test_only_conflicts_the_person_decided_are_copied_in(
    lab: Session, tmp_path: Path, conflict: FakeProbe
) -> None:
    old = tmp_path / "old.sqlite3"
    copy = sqlite3.connect(old)
    lab.catalog.backup(copy)
    (conflict_id,) = copy.execute("SELECT id FROM sync_conflicts").fetchone()
    copy.execute(
        "UPDATE sync_conflicts SET resolution = 'superseded', resolved_at = 1 WHERE id = ?",
        (conflict_id,),
    )
    copy.execute(
        "INSERT INTO sync_conflicts (pair_id, path, pc_sha256, key_sha256, detected_at,"
        " resolution, resolved_at) SELECT pair_id, 'autre.txt', pc_sha256, key_sha256,"
        " detected_at, 'key', 2 FROM sync_conflicts WHERE id = ?",
        (conflict_id,),
    )
    for statement in (
        "DROP TRIGGER decision_log_no_update",
        "DROP TRIGGER decision_log_no_delete",
        "DROP TABLE decision_log",
        f"PRAGMA user_version = {LATEST_SCHEMA_VERSION - 1}",
    ):
        copy.execute(statement)
    copy.commit()
    copy.close()
    migrated = open_catalog(old, application_version="0.25.0")
    found = SqliteDecisionLog(migrated).since(None)
    migrated.close()
    assert [(d.kind, d.detail) for d in found] == [(DecisionKind.CONFLICT, "autre.txt\tkey")]
