"""Réglages (milestone 09 k): the shared lock, automatic copies, frequency, retention, start."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from tests.integration.lab_world import Session
from tests.integration.test_drive_care import World

from syncforge.application.automation import FOREVER, retention_policy
from syncforge.application.errors import SyncForgeError
from syncforge.application.ports.automation import Unavailable
from syncforge.domain.enums import ScheduleKind, SetPolicy
from syncforge.domain.retention import DEFAULT_POLICY, RetentionPolicy
from syncforge.infrastructure.automation import Automation
from syncforge.infrastructure.catalog.retention_settings import load_policy, save_policy
from syncforge.infrastructure.catalog.schedules import SqliteScheduleCatalog
from syncforge.infrastructure.drives import load_drives
from syncforge.infrastructure.first_run import NotPossible
from syncforge.infrastructure.run_lock import RUN_LOCK, Busy, exclusive, holder, take_run_lock
from syncforge.interfaces.cli import lab as lab_module
from syncforge.interfaces.cli.lab import OK

pytestmark = pytest.mark.integration


class FakeScheduler:
    available = True

    def __init__(self, *, refuse: bool = False) -> None:
        self.registered = False
        self.refuse = refuse
        self.created = 0

    def present(self) -> bool:
        return self.registered

    def create(self) -> None:
        if self.refuse:
            raise SyncForgeError("Windows a refusé de créer la tâche automatique.")
        self.registered = True
        self.created += 1

    def remove(self) -> None:
        self.registered = False


class FakeStartup:
    available = True

    def __init__(self) -> None:
        self.on = False

    def enabled(self) -> bool:
        return self.on

    def enable(self) -> None:
        self.on = True

    def disable(self) -> None:
        self.on = False


def automation(world: World, scheduler: object = None, startup: object = None) -> Automation:
    return Automation(
        world.catalog_path,
        scheduler or FakeScheduler(),  # type: ignore[arg-type]
        startup or FakeStartup(),  # type: ignore[arg-type]
        clock=world.clock,
    )


def tasks(lab: Session) -> list[tuple[ScheduleKind, timedelta]]:
    return sorted(
        ((t.kind, t.period) for t in SqliteScheduleCatalog(lab.catalog).all()),
        key=lambda item: (str(item[0]), item[1]),
    )


# ----- The shared lock -------------------------------------------------------------------------


def test_the_application_and_the_automatic_pass_never_work_together(tmp_path: Path) -> None:
    with exclusive(tmp_path):
        assert holder(tmp_path) == "app"
        with pytest.raises(Busy, match="déjà en train de travailler"), exclusive(tmp_path):
            pass
    assert not (tmp_path / RUN_LOCK).exists()
    lock = take_run_lock(tmp_path, datetime.now(UTC))
    assert lock is not None and holder(tmp_path) == "run-due"
    with (
        pytest.raises(Busy, match="passage automatique de SyncForge est en cours"),
        exclusive(tmp_path),
    ):
        pass
    lock.unlink()
    with pytest.raises(ZeroDivisionError), exclusive(tmp_path):
        raise ZeroDivisionError
    assert not (tmp_path / RUN_LOCK).exists()  # released even after an error


def test_the_automatic_pass_skips_its_turn_while_the_application_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    folder = tmp_path / "SyncForge"
    with exclusive(folder):
        assert lab_module.main(["run-due"]) == OK
    log = (folder / lab_module.AUTOMATIC_LOG).read_text(encoding="utf-8")
    assert "skipped, SyncForge is busy (app)" in log
    assert not (folder / "lab-catalog.sqlite3").exists()  # the catalog was not even opened


# ----- Automatic copies -------------------------------------------------------------------------


def test_switching_on_sets_only_what_had_no_frequency(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab, SetPolicy.VERSIONED, SetPolicy.MIRROR, SetPolicy.TWO_WAY)
    scheduler = FakeScheduler()
    service = automation(world, scheduler)
    service.set_frequency("Documents mirror", timedelta(days=7))
    preview = service.defaults()
    assert preview.folders == ("Documents", "Documents sync") and preview.drives == ("KEY",)
    assert not scheduler.registered  # the preview changes nothing
    assert service.switch_on() == preview
    assert scheduler.registered
    assert tasks(lab) == [
        (ScheduleKind.BACKUP, timedelta(days=1)),
        (ScheduleKind.BACKUP, timedelta(days=7)),
        (ScheduleKind.SYNC, timedelta(days=1)),
        (ScheduleKind.VERIFY, timedelta(days=7)),
    ]
    assert service.switch_on().folders == ()  # twice: nothing more is added
    assert len(tasks(lab)) == 4 and scheduler.created == 2
    view = service.view()
    assert view.task_present
    assert [(f.name, f.every) for f in view.folders] == [
        ("Documents", timedelta(days=1)),
        ("Documents mirror", timedelta(days=7)),
        ("Documents sync", timedelta(days=1)),
    ]
    service.switch_off()
    assert not scheduler.registered and len(tasks(lab)) == 4  # the frequencies stay


def test_a_refused_task_changes_no_frequency(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    service = automation(world, FakeScheduler(refuse=True))
    with pytest.raises(SyncForgeError, match="refusé"):
        service.switch_on()
    assert tasks(lab) == []


def test_without_windows_nothing_is_registered(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    service = automation(world, Unavailable(), Unavailable())
    view = service.view()
    assert not view.scheduler_available and not view.task_present
    assert not view.startup_available and not view.startup_on
    with pytest.raises(NotPossible, match="demandent Windows"):
        service.switch_on()
    with pytest.raises(NotPossible, match="demande Windows"):
        service.set_startup(True)
    service.switch_off()  # nothing to remove: no error
    assert tasks(lab) == []


def test_the_frequency_of_a_folder(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab, SetPolicy.VERSIONED, SetPolicy.TWO_WAY)
    service = automation(world)
    service.set_frequency("Documents", timedelta(hours=6))
    service.set_frequency("Documents sync", timedelta(days=7))
    assert tasks(lab) == [
        (ScheduleKind.BACKUP, timedelta(hours=6)),
        (ScheduleKind.SYNC, timedelta(days=7)),
    ]
    world.copy()
    task = next(t for t in SqliteScheduleCatalog(lab.catalog).all() if t.set_id is not None)
    SqliteScheduleCatalog(lab.catalog).record_run(task.id, at=lab.now, status="ok", done=True)
    service.set_frequency("Documents", timedelta(days=1))
    changed = next(t for t in SqliteScheduleCatalog(lab.catalog).all() if t.set_id is not None)
    assert changed.period == timedelta(days=1) and changed.last_run_at == lab.now
    service.set_frequency("Documents", None)
    service.set_frequency("Documents", None)  # twice: no error
    assert tasks(lab) == [(ScheduleKind.SYNC, timedelta(days=7))]
    with pytest.raises(NotPossible, match="n'est pas suivi"):
        service.set_frequency("Inconnu", timedelta(days=1))


def test_start_with_windows(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    startup = FakeStartup()
    service = automation(world, startup=startup)
    service.set_startup(True)
    assert startup.on and service.view().startup_on
    service.set_startup(False)
    assert not startup.on


# ----- Retention for every drive ------------------------------------------------------------


def test_the_retention_rules_are_kept_in_the_catalog(lab: Session) -> None:
    assert load_policy(lab.catalog) == DEFAULT_POLICY
    longer = RetentionPolicy(timedelta(days=30), timedelta(days=90), FOREVER)
    save_policy(lab.catalog, longer, at=lab.now)
    assert load_policy(lab.catalog) == longer
    save_policy(lab.catalog, DEFAULT_POLICY, at=lab.now)
    assert load_policy(lab.catalog) == DEFAULT_POLICY
    with pytest.raises(ValueError, match="au moins égale à la précédente"):
        retention_policy(timedelta(days=30), timedelta(days=7), FOREVER)


def test_the_rules_chosen_count_everywhere_and_delete_nothing(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    for number in range(2):  # versions three weeks apart, then a year and more later
        lab.now += timedelta(days=21)
        (world.docs / "lettre.txt").write_text(f"bonjour v{number + 2}", encoding="utf-8")
        world.copy()
    lab.now += timedelta(days=400)
    versions = world.root / "SyncForge Backups" / "Documents" / "SyncForge Versions"
    assert len(world.care.cleanup_preview(world.volume_id).lines) == 2  # default: past 12 months
    service = automation(world)
    service.set_policy(RetentionPolicy(timedelta(days=7), timedelta(days=30), FOREVER))
    assert len(list(versions.rglob("lettre*"))) == 2  # changing the rules deletes nothing
    assert world.care.cleanup_preview(world.volume_id).lines == ()  # one a week, for ever
    assert load_drives(lab.catalog, world.probe, lab.now).drives[0].cleanup_copies == 0
    assert lab("cleanup", world.key.mount_point, "--list", probe=world.probe) == OK
    assert "Nothing to delete" in lab.output
    outcome = world.care.cleanup(world.volume_id, [])
    assert outcome.deleted == 0
    service.set_policy(DEFAULT_POLICY)
    assert len(world.care.cleanup_preview(world.volume_id).lines) == 2
