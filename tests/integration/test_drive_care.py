"""Act on one drive from the Supports page (milestone 09 j, D09-d)."""

import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from tests.integration.lab_world import FakeProbe, Session, drive

from syncforge.application.first_run import Progress, StopRequest
from syncforge.domain.enums import ScheduleKind, SetPolicy, VolumeEventKind
from syncforge.domain.identifiers import VolumeId
from syncforge.infrastructure.catalog.retention import SqliteRetentionCatalog
from syncforge.infrastructure.catalog.schedules import SqliteScheduleCatalog
from syncforge.infrastructure.drive_care import DriveCare
from syncforge.infrastructure.drives import load_drives
from syncforge.infrastructure.first_run import Choice, FirstRun, NotPossible
from syncforge.infrastructure.protections import Protections
from syncforge.interfaces.cli.lab import OK

pytestmark = pytest.mark.integration


class World:
    """A folder protected on the key ``D``, and the services the window uses."""

    def __init__(self, tmp_path: Path, lab: Session, *policies: SetPolicy) -> None:
        self.lab = lab
        self.docs = tmp_path / "Documents"
        (self.docs / "Factures").mkdir(parents=True)
        (self.docs / "lettre.txt").write_text("bonjour", encoding="utf-8")
        (self.docs / "Factures" / "janvier.txt").write_text("janvier!", encoding="utf-8")
        self.key = drive(tmp_path / "D")
        self.root = Path(self.key.mount_point)
        self.probe = FakeProbe(self.key)
        self.catalog_path = tmp_path / "lab.sqlite3"
        setup = FirstRun(
            self.catalog_path, self.probe, pc_store=tmp_path / "store", clock=self.clock
        )
        for policy in policies or (SetPolicy.VERSIONED,):
            assert setup.start(
                Choice(self.docs, self.key.mount_point, policy), Progress(), StopRequest()
            ).done
        self.protections = Protections(
            self.catalog_path, self.probe, pc_store=tmp_path / "store", clock=self.clock
        )
        self.care = DriveCare(self.catalog_path, self.probe, clock=self.clock)
        (record,) = lab.registry.all_records()
        self.volume_id: VolumeId = record.volume_id

    def clock(self) -> datetime:
        return self.lab.now

    def unplugged(self) -> DriveCare:
        return DriveCare(self.catalog_path, FakeProbe(), clock=self.clock)

    def copy(self, name: str = "Documents") -> None:
        assert self.protections.run_now(name, Progress(), StopRequest()).done

    def drive_files(self) -> dict[str, bytes]:
        return {
            str(p.relative_to(self.root)): p.read_bytes()
            for p in self.root.rglob("*")
            if p.is_file() and ".syncforge" not in p.parts
        }

    def verify_tasks(self) -> list[tuple[timedelta, object]]:
        return [
            (t.period, t.last_run_at)
            for t in SqliteScheduleCatalog(self.lab.catalog).all()
            if t.kind is ScheduleKind.VERIFY and t.volume_id == self.volume_id
        ]


def backup_copy(world: World, name: str) -> Path:
    return world.root / "SyncForge Backups" / "Documents" / name


# ----- Check now ------------------------------------------------------------------------------


def test_check_now_reads_every_copy_and_changes_nothing(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    before = world.drive_files()
    progress = Progress()
    outcome = world.care.verify(world.volume_id, progress, StopRequest())
    assert outcome.healthy and outcome.verified == 2 and outcome.label == "KEY"
    assert not outcome.damaged and not outcome.missing and outcome.bytes_read == 15
    assert outcome.recovery_problem is None
    assert (progress.done, progress.total) == (2, 2)
    assert world.drive_files() == before
    check = load_drives(lab.catalog, world.probe, lab.now).drives[0].record.last_check
    assert check is not None and (check.verified, check.damaged, check.missing) == (2, 0, 0)


def test_check_now_finds_damaged_and_missing_copies(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    backup_copy(world, "lettre.txt").write_text("BONJOUR", encoding="utf-8")  # same size
    backup_copy(world, "Factures/janvier.txt").unlink()
    outcome = world.care.verify(world.volume_id, Progress(), StopRequest())
    assert not outcome.healthy and outcome.verified == 0
    assert outcome.damaged == ("SyncForge Backups/Documents/lettre.txt",)
    assert outcome.missing == ("SyncForge Backups/Documents/Factures/janvier.txt",)
    assert backup_copy(world, "lettre.txt").read_text(encoding="utf-8") == "BONJOUR"
    world.copy()  # the next backup copies both files again
    again = world.care.verify(world.volume_id, Progress(), StopRequest())
    assert again.healthy and again.verified == 2


def test_check_now_covers_the_two_way_files(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab, SetPolicy.TWO_WAY)
    key_side = world.root / "SyncForge Sync" / "Documents" / "lettre.txt"
    stat = key_side.stat()
    key_side.write_text("BONJOUR", encoding="utf-8")
    os.utime(key_side, ns=(stat.st_atime_ns, stat.st_mtime_ns))  # same size and time
    outcome = world.care.verify(world.volume_id, Progress(), StopRequest())
    assert outcome.damaged == ("SyncForge Sync/Documents/lettre.txt",)
    assert outcome.verified == 1 and not outcome.missing


def test_a_stopped_check_is_said_and_not_counted_as_done(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.care.set_check_every(world.volume_id, timedelta(days=7))
    stop = StopRequest()
    stop.request()
    outcome = world.care.verify(world.volume_id, Progress(), stop)
    assert outcome.cancelled and not outcome.healthy and outcome.verified == 0
    assert world.verify_tasks() == [(timedelta(days=7), None)]
    done = world.care.verify(world.volume_id, Progress(), StopRequest())
    assert done.healthy
    assert world.verify_tasks() == [(timedelta(days=7), lab.now)]


def test_check_now_needs_the_drive_recognised(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    with pytest.raises(NotPossible, match="pas branché"):
        world.unplugged().verify(world.volume_id, Progress(), StopRequest())
    other = drive(tmp_path / "E", label="AUTRE")
    elsewhere = DriveCare(world.catalog_path, FakeProbe(other), clock=world.clock)
    with pytest.raises(NotPossible, match="pas reconnu avec certitude"):  # same serial
        elsewhere.verify(world.volume_id, Progress(), StopRequest())
    assert list(Path(other.mount_point).iterdir()) == []


# ----- Automatic check ---------------------------------------------------------------------


def test_the_automatic_check_is_set_changed_and_removed(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    away = world.unplugged()  # works with the drive unplugged
    away.set_check_every(world.volume_id, timedelta(days=7))
    assert world.verify_tasks() == [(timedelta(days=7), None)]
    world.care.verify(world.volume_id, Progress(), StopRequest())
    away.set_check_every(world.volume_id, timedelta(days=1))
    assert world.verify_tasks() == [(timedelta(days=1), lab.now)]  # the last check is kept
    view = load_drives(lab.catalog, world.probe, lab.now)
    assert view.drives[0].record.check_every == timedelta(days=1)
    away.set_check_every(world.volume_id, None)
    assert world.verify_tasks() == []
    away.set_check_every(world.volume_id, None)  # twice: still nothing, no error
    assert world.verify_tasks() == []


# ----- Clean up ---------------------------------------------------------------------------------


def aged(world: World, versions: int = 2) -> None:
    """Old versions of lettre.txt, then a year later: the rules allow to delete them."""
    for number in range(versions):
        world.lab.now += timedelta(hours=1)
        (world.docs / "lettre.txt").write_text(f"bonjour v{number + 2}", encoding="utf-8")
        world.copy()
    world.lab.now += timedelta(days=400)


def test_clean_up_lists_then_deletes_the_versions_the_rules_allow(
    lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    aged(world)
    versions = world.root / "SyncForge Backups" / "Documents" / "SyncForge Versions"
    assert len(list(versions.rglob("lettre*"))) == 2
    preview = world.care.cleanup_preview(world.volume_id)
    assert len(preview.lines) == 2 and preview.freed_bytes == 17  # past 12 months: all old
    assert preview.lines[0].path.endswith(".txt") and preview.free_bytes > 0
    assert len(list(versions.rglob("lettre*"))) == 2  # the preview deletes nothing
    outcome = world.care.cleanup(world.volume_id, [line.copy_id for line in preview.lines])
    assert (outcome.deleted, outcome.freed_bytes, outcome.kept) == (2, 17, ())
    assert outcome.recovery_problem is None
    assert list(versions.rglob("lettre*")) == []
    assert backup_copy(world, "lettre.txt").read_text(encoding="utf-8") == "bonjour v3"
    assert world.care.cleanup_preview(world.volume_id).lines == ()


def test_clean_up_never_deletes_a_current_or_protected_version(
    lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    aged(world, versions=3)
    preview = world.care.cleanup_preview(world.volume_id)
    assert len(preview.lines) == 3
    retention = SqliteRetentionCatalog(lab.catalog)
    stored = retention.stored_versions(world.volume_id)
    oldest = next(c for c in stored if c.copy_id == preview.lines[0].copy_id)
    assert retention.protect(oldest.version_id, at=lab.now, note="garder")  # after the preview
    current = [c.copy_id for c in stored if c.current]
    outcome = world.care.cleanup(
        world.volume_id, [*(line.copy_id for line in preview.lines), *current]
    )
    assert outcome.deleted == 2
    kept = dict(outcome.kept)
    assert str(oldest.path) in kept and len(kept) == 1 + len(current)
    assert all(reason == "les règles la gardent désormais" for reason in kept.values())
    assert backup_copy(world, "lettre.txt").is_file()
    assert (world.root / str(oldest.path)).is_file()


def test_clean_up_needs_the_drive_recognised_and_writable(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    aged(world)
    with pytest.raises(NotPossible, match="pas branché"):
        world.unplugged().cleanup_preview(world.volume_id)
    preview = world.care.cleanup_preview(world.volume_id)
    read_only = drive(world.root, read_only=True)
    locked = DriveCare(world.catalog_path, FakeProbe(read_only), clock=world.clock)
    with pytest.raises(NotPossible, match="lecture seule"):
        locked.cleanup(world.volume_id, [line.copy_id for line in preview.lines])
    assert world.care.cleanup_preview(world.volume_id) == preview


def test_the_lab_clean_up_still_works(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    aged(world)
    assert lab("cleanup", world.key.mount_point, probe=world.probe) == OK
    assert "Deleted 2 old version(s), 17 B freed." in lab.output


# ----- Rename -----------------------------------------------------------------------------------


def test_a_new_name_is_shown_and_nothing_is_written_on_the_drive(
    lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    before = {p: p.read_bytes() for p in world.root.rglob("*") if p.is_file()}
    assert world.care.rename(world.volume_id, "  Clé   bleue ") == "Clé bleue"
    assert {p: p.read_bytes() for p in world.root.rglob("*") if p.is_file()} == before
    view = load_drives(lab.catalog, world.probe, lab.now)
    assert view.drives[0].record.label == "Clé bleue"
    events = lab.registry.events(world.volume_id)
    assert events[-1].kind is VolumeEventKind.LABEL_CHANGED
    assert dict(events[-1].details) == {"by": "owner", "new": "Clé bleue", "old": "KEY"}
    assert lab("list", probe=world.probe) == OK  # the lab reads the label "KEY" again
    assert lab.registry.get(world.volume_id).label == "Clé bleue"  # type: ignore[union-attr]
    outcome = world.care.verify(world.volume_id, Progress(), StopRequest())
    assert outcome.label == "Clé bleue"


def test_a_bad_name_is_refused_with_its_reason(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    second = drive(tmp_path / "E", label="AUTRE")
    assert lab("enroll", second.mount_point, probe=FakeProbe(second)) == OK
    for text, reason in (
        ("   ", "vide"),
        ("x" * 41, "40 caractères"),
        ("a\tb\x07", "invisible"),
        ("autre", "s'appelle déjà"),
    ):
        with pytest.raises(NotPossible, match=reason):
            world.unplugged().rename(world.volume_id, text)
    assert lab.registry.get(world.volume_id).label == "KEY"  # type: ignore[union-attr]
    assert world.unplugged().rename(world.volume_id, "KEY") == "KEY"  # its own name: fine


def test_clean_up_deletes_only_the_versions_chosen(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    aged(world)
    first, second = world.care.cleanup_preview(world.volume_id).lines
    outcome = world.care.cleanup(world.volume_id, [first.copy_id])
    assert outcome.deleted == 1 and outcome.freed_bytes == first.size_bytes
    assert world.care.cleanup_preview(world.volume_id).lines == (second,)


def test_clean_up_judges_the_rules_again_just_before(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    aged(world)
    preview = world.care.cleanup_preview(world.volume_id)
    lab.now -= timedelta(days=400)  # judged today, the rules keep every version
    outcome = world.care.cleanup(world.volume_id, [line.copy_id for line in preview.lines])
    assert outcome.deleted == 0 and len(outcome.kept) == 2
    versions = world.root / "SyncForge Backups" / "Documents" / "SyncForge Versions"
    assert len(list(versions.rglob("lettre*"))) == 2
