"""The first-run assistant's service: drives, checks, simulation, first copy."""

from pathlib import Path

import pytest
from tests.integration.lab_world import FakeProbe, Session, drive

from syncforge.application.first_run import DriveState, Progress, StopRequest
from syncforge.application.ports.volumes import DriveType
from syncforge.domain.enums import SetPolicy
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.sync import SqliteSyncCatalog
from syncforge.infrastructure.first_run import Choice, FirstRun, NotPossible
from syncforge.interfaces.cli.lab import OK

pytestmark = pytest.mark.integration


@pytest.fixture
def documents(tmp_path: Path) -> Path:
    docs = tmp_path / "Documents"
    (docs / "Factures").mkdir(parents=True)
    (docs / "lettre.txt").write_text("bonjour", encoding="utf-8")
    (docs / "Factures" / "janvier.txt").write_text("janvier!", encoding="utf-8")
    return docs


def service(tmp_path: Path, probe: FakeProbe, lab: Session) -> FirstRun:
    return FirstRun(
        tmp_path / "lab.sqlite3", probe, pc_store=tmp_path / "store", clock=lambda: lab.now
    )


def test_drive_states(lab: Session, tmp_path: Path) -> None:
    new = drive(tmp_path / "D", label="NEUVE")
    fixed = drive(tmp_path / "C", label="SYSTEME", kind=DriveType.FIXED)
    locked = drive(tmp_path / "E", label="LOCK", read_only=True)
    states = {
        o.label: o.state for o in service(tmp_path, FakeProbe(new, fixed, locked), lab).drives()
    }
    assert states == {
        "NEUVE": DriveState.NEW,
        "SYSTEME": DriveState.NOT_REMOVABLE,
        "LOCK": DriveState.READ_ONLY,
    }
    probe = FakeProbe(new)
    assert lab("enroll", new.mount_point, probe=probe) == OK
    (ready,) = service(tmp_path, probe, lab).drives()
    assert ready.state is DriveState.READY and ready.usable and ready.free_bytes


def test_simulation_writes_nothing(lab: Session, tmp_path: Path, documents: Path) -> None:
    key = drive(tmp_path / "D")
    setup = service(tmp_path, FakeProbe(key), lab)
    assert setup.nothing_protected()
    simulation = setup.simulate(Choice(documents, key.mount_point, SetPolicy.VERSIONED))
    assert (simulation.name, simulation.files, simulation.bytes_to_copy) == ("Documents", 2, 15)
    assert simulation.prepare_drive and simulation.enough_space
    assert simulation.destination == str(Path(key.mount_point) / "SyncForge Backups" / "Documents")
    assert list(Path(key.mount_point).iterdir()) == []  # not even prepared
    assert setup.nothing_protected()


def test_first_backup_prepares_the_drive_and_copies(
    lab: Session, tmp_path: Path, documents: Path
) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    setup = service(tmp_path, probe, lab)
    progress = Progress()
    started = setup.start(
        Choice(documents, key.mount_point, SetPolicy.VERSIONED), progress, StopRequest()
    )
    assert started.done and started.copied == 2 and started.bytes_copied == 15
    assert started.recovery_problem is None
    assert progress.total == 2 and progress.done == 2
    root = Path(key.mount_point)
    assert (root / ".syncforge" / "volume.json").is_file()
    assert (root / ".syncforge" / "recovery" / "recovery-manifest.json").is_file()
    assert (root / "SyncForge Backups" / "Documents" / "Factures" / "janvier.txt").read_text(
        encoding="utf-8"
    ) == "janvier!"
    assert not setup.nothing_protected()
    # The lab sees the same backup and continues it.
    (documents / "lettre.txt").write_text("bonjour 2", encoding="utf-8")
    assert lab("backup", str(documents), key.mount_point, probe=probe) == OK
    assert "copied: 1" in lab.output


def test_a_mirror_and_a_sync_have_the_lab_names(
    lab: Session, tmp_path: Path, documents: Path
) -> None:
    key = drive(tmp_path / "D")
    setup = service(tmp_path, FakeProbe(key), lab)
    mirror = setup.start(
        Choice(documents, key.mount_point, SetPolicy.MIRROR), Progress(), StopRequest()
    )
    assert mirror.done and mirror.name == "Documents mirror"
    work = tmp_path / "Travail"
    work.mkdir()
    (work / "notes.txt").write_text("notes", encoding="utf-8")
    on_key = Path(key.mount_point) / "SyncForge Sync" / "Travail"
    on_key.mkdir(parents=True)
    (on_key / "plan.txt").write_text("plan", encoding="utf-8")
    choice = Choice(work, key.mount_point, SetPolicy.TWO_WAY)
    simulation = setup.simulate(choice)
    assert (simulation.files, simulation.from_drive, simulation.prepare_drive) == (1, 1, False)
    sync = setup.start(choice, Progress(), StopRequest())
    assert sync.done and (sync.copied, sync.to_computer) == (1, 1)
    assert (work / "plan.txt").read_text(encoding="utf-8") == "plan"
    assert (on_key / "notes.txt").read_text(encoding="utf-8") == "notes"
    db = lab.catalog
    assert SqliteBackupCatalog(db).find_set("Documents mirror") is not None
    assert SqliteSyncCatalog(db).find_pair("Travail sync") is not None


def test_what_is_refused(lab: Session, tmp_path: Path, documents: Path) -> None:
    key = drive(tmp_path / "D")
    fixed = drive(tmp_path / "C", label="SYSTEME", kind=DriveType.FIXED)
    setup = service(tmp_path, FakeProbe(key, fixed), lab)
    with pytest.raises(NotPossible, match="n'existe pas"):
        setup.check_folder(tmp_path / "nowhere")
    with pytest.raises(NotPossible, match="disque entier"):
        setup.check_folder(Path(tmp_path.anchor))
    with pytest.raises(NotPossible, match="ne peut pas écrire"):
        setup.simulate(Choice(documents, fixed.mount_point, SetPolicy.VERSIONED))
    inside = Path(key.mount_point) / "Photos"
    inside.mkdir()
    with pytest.raises(NotPossible, match="sur la clé elle-même"):
        setup.simulate(Choice(inside, key.mount_point, SetPolicy.VERSIONED))
    with pytest.raises(NotPossible, match="plus branchée"):
        setup.simulate(Choice(documents, str(tmp_path / "Z"), SetPolicy.VERSIONED))
    setup.start(Choice(documents, key.mount_point, SetPolicy.VERSIONED), Progress(), StopRequest())
    with pytest.raises(NotPossible, match="déjà protégé"):
        setup.name_for(documents, SetPolicy.VERSIONED)
    with pytest.raises(NotPossible, match="déjà protégé"):
        setup.simulate(Choice(documents, key.mount_point, SetPolicy.VERSIONED))
    assert setup.name_for(documents, SetPolicy.MIRROR) == "Documents mirror"


def test_not_enough_space_writes_nothing(
    lab: Session, tmp_path: Path, documents: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter

    key = drive(tmp_path / "D")
    setup = service(tmp_path, FakeProbe(key), lab)
    monkeypatch.setattr(LocalVolumeAdapter, "free_bytes", property(lambda _: 1000))
    choice = Choice(documents, key.mount_point, SetPolicy.VERSIONED)
    assert not setup.simulate(choice).enough_space
    with pytest.raises(NotPossible, match="Pas assez de place"):
        setup.start(choice, Progress(), StopRequest())
    assert list(Path(key.mount_point).iterdir()) == []
    assert setup.nothing_protected()


def test_a_stop_request_stops_after_the_file_in_progress(
    lab: Session, tmp_path: Path, documents: Path
) -> None:
    key = drive(tmp_path / "D")
    stop = StopRequest()
    stop.request()
    started = service(tmp_path, FakeProbe(key), lab).start(
        Choice(documents, key.mount_point, SetPolicy.VERSIONED), Progress(), stop
    )
    assert started.status == "cancelled" and not started.done and started.copied == 0


def test_a_drive_of_uncertain_identity_is_never_written(
    lab: Session, tmp_path: Path, documents: Path
) -> None:
    key = drive(tmp_path / "D")
    (Path(key.mount_point) / ".syncforge").mkdir()
    (Path(key.mount_point) / ".syncforge" / "volume.json").write_text("abîmé", encoding="utf-8")
    setup = service(tmp_path, FakeProbe(key), lab)
    (option,) = setup.drives()
    assert option.state is DriveState.UNCERTAIN and not option.usable
    with pytest.raises(NotPossible, match="ne peut pas écrire"):
        setup.start(
            Choice(documents, key.mount_point, SetPolicy.VERSIONED), Progress(), StopRequest()
        )
    assert sorted(p.name for p in Path(key.mount_point).rglob("*")) == [".syncforge", "volume.json"]


def test_a_backup_and_a_mirror_of_the_same_folder_stay_apart(
    lab: Session, tmp_path: Path, documents: Path
) -> None:
    """Lab of 09 f: one folder, two protections. Each writes only in its own place."""
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    setup = service(tmp_path, probe, lab)
    for policy in (SetPolicy.VERSIONED, SetPolicy.MIRROR):
        assert setup.start(
            Choice(documents, key.mount_point, policy), Progress(), StopRequest()
        ).done
    root = Path(key.mount_point)
    backup, mirror = (
        root / "SyncForge Backups" / "Documents",
        root / "SyncForge Mirrors" / "Documents",
    )
    catalog = SqliteBackupCatalog(lab.catalog)
    sets = {s.name: s for s in catalog.list_sets()}
    assert set(sets) == {"Documents", "Documents mirror"}
    assert sets["Documents"].id != sets["Documents mirror"].id
    assert sets["Documents"].source_root == sets["Documents mirror"].source_root

    # A file deleted from the computer, its deletion confirmed in the mirror:
    # only the mirror's copy goes to the mirror's trash; the backup keeps its copy.
    (documents / "lettre.txt").unlink()
    (documents / "Factures" / "janvier.txt").write_text("janvier v2", encoding="utf-8")
    lab.answer = "YES"
    assert lab("mirror", str(documents), key.mount_point, probe=probe) == OK
    assert lab("backup", str(documents), key.mount_point, probe=probe) == OK
    assert not (mirror / "lettre.txt").exists()
    assert [p.parent.name for p in mirror.rglob("lettre*.txt")] == ["SyncForge Trash"]
    assert (backup / "lettre.txt").read_text(encoding="utf-8") == "bonjour"
    # Each keeps the old version of the modified file in its own folder.
    for place in (backup, mirror):
        (old,) = (place / "SyncForge Versions").rglob("janvier*.txt")
        assert old.read_text(encoding="utf-8") == "janvier!"
        assert (place / "Factures" / "janvier.txt").read_text(encoding="utf-8") == "janvier v2"
    # Nothing of one protection is written in the other's folder.
    assert not list(backup.rglob("SyncForge Trash"))
    tracked = catalog.tracked_files(sets["Documents"].id)
    assert {str(p) for p in tracked} == {"lettre.txt", "Factures/janvier.txt"}
