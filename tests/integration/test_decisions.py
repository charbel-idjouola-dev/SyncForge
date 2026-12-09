"""Decisions waiting for the owner, carried out with the lab's protections."""

import stat
from pathlib import Path

import pytest
from tests.integration.lab_world import FakeProbe, Session, drive

from syncforge.domain.enums import ConflictChoice, SetPolicy
from syncforge.domain.paths import make_relative_path
from syncforge.infrastructure.decisions import Decisions, NotPossible, Side
from syncforge.interfaces.cli.lab import OK

pytestmark = pytest.mark.integration


def p(value: str):
    return make_relative_path(value)


def decisions(lab: Session, tmp_path: Path, probe: FakeProbe) -> Decisions:
    return Decisions(
        tmp_path / "lab.sqlite3", probe, pc_store=tmp_path / "store", clock=lambda: lab.now
    )


def files_under(root: Path) -> dict[str, str]:
    return {
        str(f.relative_to(root)).replace("\\", "/"): f.read_text()
        for f in root.rglob("*")
        if f.is_file() and ".syncforge" not in f.parts
    }


@pytest.fixture
def conflict(lab: Session, tmp_path: Path) -> FakeProbe:
    """A two-way folder ``Work`` with a conflict on notes.txt."""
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


def test_conflicts_are_listed_with_both_sides(
    lab: Session, tmp_path: Path, conflict: FakeProbe
) -> None:
    (view,) = decisions(lab, tmp_path, conflict).conflicts()
    assert (view.folder, view.path, view.drive_label) == ("Work sync", p("notes.txt"), "KEY")
    assert view.drive_connected
    assert view.computer is not None and view.computer.size_bytes == len("computer")
    assert view.drive is not None and view.drive.size_bytes == len("drive!")


def test_resolving_for_the_computer_keeps_the_drive_version(
    lab: Session, tmp_path: Path, conflict: FakeProbe
) -> None:
    service = decisions(lab, tmp_path, conflict)
    outcome = service.resolve("Work sync", p("notes.txt"), ConflictChoice.PC)
    assert outcome.done
    assert service.conflicts() == []
    key_files = files_under(tmp_path / "D")
    assert key_files["SyncForge Sync/Work/notes.txt"] == "computer"
    assert "drive!" in key_files.values()  # the drive's version, kept in SyncForge Versions
    assert (tmp_path / "Work" / "notes.txt").read_text() == "computer"


def test_resolving_for_both_renames_the_drive_version(
    lab: Session, tmp_path: Path, conflict: FakeProbe
) -> None:
    outcome = decisions(lab, tmp_path, conflict).resolve(
        "Work sync", p("notes.txt"), ConflictChoice.BOTH
    )
    assert outcome.renamed is not None
    assert (tmp_path / "Work" / str(outcome.renamed)).read_text() == "drive!"
    assert (tmp_path / "Work" / "notes.txt").read_text() == "computer"


def test_nothing_is_written_when_the_drive_is_away(
    lab: Session, tmp_path: Path, conflict: FakeProbe
) -> None:
    service = decisions(lab, tmp_path, FakeProbe())
    (view,) = service.conflicts()
    assert not view.drive_connected and view.drive is None
    before = files_under(tmp_path / "Work")
    with pytest.raises(NotPossible):
        service.resolve("Work sync", p("notes.txt"), ConflictChoice.KEY)
    assert files_under(tmp_path / "Work") == before
    assert len(service.conflicts()) == 1


def test_a_copy_is_opened_never_the_original(
    lab: Session, tmp_path: Path, conflict: FakeProbe
) -> None:
    service = decisions(lab, tmp_path, conflict)
    copy = service.copy_for_viewing("Work sync", p("notes.txt"), Side.DRIVE, tmp_path / "view")
    assert copy.read_text() == "drive!"
    assert copy.name == "notes (cle).txt"
    assert not copy.stat().st_mode & stat.S_IWUSR
    mine = service.copy_for_viewing("Work sync", p("notes.txt"), Side.COMPUTER, tmp_path / "view")
    assert mine.read_text() == "computer" and mine.name == "notes (PC).txt"
    assert (tmp_path / "D" / "SyncForge Sync" / "Work" / "notes.txt").read_text() == "drive!"


def test_mirror_deletions_only_the_chosen_ones(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    photos = tmp_path / "Photos"
    photos.mkdir()
    for name in ("a.jpg", "b.jpg", "c.jpg"):
        (photos / name).write_text(name)
    assert lab("enroll", key.mount_point, probe=probe) == OK
    assert lab("mirror", str(photos), key.mount_point, probe=probe) == OK
    (photos / "a.jpg").unlink()
    (photos / "b.jpg").unlink()
    (photos / "d.jpg").write_text("new")
    service = decisions(lab, tmp_path, probe)
    assert [(f.name, f.policy) for f in service.folders()] == [("Photos mirror", SetPolicy.MIRROR)]

    proposal = service.find_deletions("Photos mirror")
    assert sorted(str(d.path) for d in proposal.deletions) == ["a.jpg", "b.jpg"]
    assert {d.deleted_on for d in proposal.deletions} == {Side.COMPUTER}
    assert proposal.to_drive == 1

    outcome = service.apply(proposal, [p("a.jpg")])
    assert outcome.done and outcome.trashed == 1
    on_key = files_under(tmp_path / "D")
    assert "SyncForge Mirrors/Photos/a.jpg" not in on_key
    assert "SyncForge Mirrors/Photos/b.jpg" in on_key  # not chosen: kept
    assert "SyncForge Mirrors/Photos/d.jpg" in on_key  # the same pass copied the new file
    assert any("SyncForge Trash/" in k and v == "a.jpg" for k, v in on_key.items())
    assert [str(d.path) for d in service.find_deletions("Photos mirror").deletions] == ["b.jpg"]


def test_two_way_deletions_on_both_sides(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    work = tmp_path / "Work"
    work.mkdir()
    for name in ("pc-gone.txt", "key-gone.txt", "stay.txt"):
        (work / name).write_text(name)
    assert lab("enroll", key.mount_point, probe=probe) == OK
    assert lab("sync", str(work), key.mount_point, probe=probe) == OK
    (work / "pc-gone.txt").unlink()
    (tmp_path / "D" / "SyncForge Sync" / "Work" / "key-gone.txt").unlink()
    service = decisions(lab, tmp_path, probe)

    proposal = service.find_deletions("Work sync")
    sides = {str(d.path): d.deleted_on for d in proposal.deletions}
    assert sides == {"pc-gone.txt": Side.COMPUTER, "key-gone.txt": Side.DRIVE}

    outcome = service.apply(proposal, [p("key-gone.txt")])
    assert outcome.done and outcome.trashed == 1
    assert not (work / "key-gone.txt").exists()
    assert "key-gone.txt" in files_under(tmp_path / "store").values()  # Sync trash on the PC
    assert (tmp_path / "D" / "SyncForge Sync" / "Work" / "pc-gone.txt").exists()  # not chosen
    again = service.find_deletions("Work sync")
    assert [str(d.path) for d in again.deletions] == ["pc-gone.txt"]


def test_only_proposed_deletions_can_be_confirmed(lab: Session, tmp_path: Path) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    work = tmp_path / "Work"
    work.mkdir()
    (work / "a.txt").write_text("a")
    assert lab("enroll", key.mount_point, probe=probe) == OK
    assert lab("sync", str(work), key.mount_point, probe=probe) == OK
    service = decisions(lab, tmp_path, probe)
    proposal = service.find_deletions("Work sync")
    assert proposal.deletions == ()
    with pytest.raises(NotPossible):
        service.apply(proposal, [p("a.txt")])
    assert (tmp_path / "D" / "SyncForge Sync" / "Work" / "a.txt").exists()


def test_deletions_need_the_drive(lab: Session, tmp_path: Path, conflict: FakeProbe) -> None:
    service = decisions(lab, tmp_path, FakeProbe())
    (folder,) = service.folders()
    assert not folder.drive_connected
    with pytest.raises(NotPossible):
        service.find_deletions("Work sync")
