"""Restoring from the application, with the lab's protections."""

from pathlib import Path

import pytest
from tests.integration.lab_world import FakeProbe, Session, drive

from syncforge.application.restore import request_for_version, requests_for
from syncforge.domain.enums import RestoreAction, SetPolicy
from syncforge.domain.paths import make_relative_path as p
from syncforge.domain.recovery import CopyKind
from syncforge.infrastructure.restoring import NotPossible, Restorer
from syncforge.interfaces.cli.lab import OK

pytestmark = pytest.mark.integration


@pytest.fixture
def world(lab: Session, tmp_path: Path) -> FakeProbe:
    """Backup ``Docs`` of folder Documents: a.txt in two versions, gone.txt deleted since."""
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    docs = tmp_path / "Documents"
    (docs / "Sub").mkdir(parents=True)
    (docs / "a.txt").write_text("first", encoding="utf-8")
    (docs / "Sub" / "c.txt").write_text("c", encoding="utf-8")
    (docs / "gone.txt").write_text("gone", encoding="utf-8")
    assert lab("enroll", key.mount_point, probe=probe) == OK
    assert lab("backup", str(docs), key.mount_point, probe=probe) == OK
    (docs / "a.txt").write_text("second!", encoding="utf-8")
    assert lab("backup", str(docs), key.mount_point, probe=probe) == OK
    (docs / "gone.txt").unlink()
    return probe


def restorer(lab: Session, tmp_path: Path, probe: FakeProbe) -> Restorer:
    return Restorer(
        tmp_path / "lab.sqlite3",
        probe,
        protection_root=tmp_path / "protection",
        clock=lambda: lab.now,
    )


def test_the_backups_and_their_files(lab: Session, tmp_path: Path, world: FakeProbe) -> None:
    service = restorer(lab, tmp_path, world)
    (choice,) = service.backups()
    assert (choice.name, choice.policy, choice.drive_label) == (
        "Documents",
        SetPolicy.VERSIONED,
        "KEY",
    )
    assert choice.drive_connected
    files = {str(f.path): f for f in service.files("Documents")}
    assert set(files) == {"a.txt", "Sub/c.txt", "gone.txt"}
    assert files["gone.txt"].deleted and not files["a.txt"].deleted
    assert [c.kind for c in files["a.txt"].copies] == [CopyKind.VERSION, CopyKind.CURRENT]


def test_files_are_listed_with_the_drive_away(
    lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    service = restorer(lab, tmp_path, FakeProbe())
    assert not service.backups()[0].drive_connected
    assert len(service.files("Documents")) == 3
    files = service.files("Documents")
    with pytest.raises(NotPossible):
        service.prepare("Documents", requests_for(files, [p("a.txt")]), None)


def test_default_destination_is_a_new_folder_beside(
    lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    service = restorer(lab, tmp_path, world)
    expected = tmp_path / f"Documents (restauré le {lab.now:%Y-%m-%d})"
    assert service.default_destination("Documents") == expected
    expected.mkdir()
    assert service.default_destination("Documents").name.endswith(" 2)")


def test_restore_into_a_new_folder(lab: Session, tmp_path: Path, world: FakeProbe) -> None:
    service = restorer(lab, tmp_path, world)
    files = service.files("Documents")
    target = service.default_destination("Documents")
    prepared = service.prepare("Documents", requests_for(files, [f.path for f in files]), target)
    assert prepared.create_destination and not target.exists()  # planning writes nothing
    assert prepared.count(RestoreAction.CREATE) == 3
    result = service.restore(prepared)
    assert result.done and result.restored == 3 and result.protection_folder is None
    assert (target / "a.txt").read_text(encoding="utf-8") == "second!"
    assert (target / "Sub" / "c.txt").read_text(encoding="utf-8") == "c"
    assert (target / "gone.txt").read_text(encoding="utf-8") == "gone"


def test_an_older_version_to_the_original_place_protects_the_current_file(
    lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    service = restorer(lab, tmp_path, world)
    a = next(f for f in service.files("Documents") if str(f.path) == "a.txt")
    old = a.copies[0]
    prepared = service.prepare("Documents", [request_for_version(a, old)], None)
    assert prepared.original_place and prepared.count(RestoreAction.REPLACE) == 1
    result = service.restore(prepared)
    assert result.done
    assert (tmp_path / "Documents" / "a.txt").read_text(encoding="utf-8") == "first"
    assert result.protection_folder is not None
    kept = [f.read_text(encoding="utf-8") for f in result.protection_folder.rglob("*.txt")]
    assert kept == ["second!"]


def test_a_deleted_file_comes_back(lab: Session, tmp_path: Path, world: FakeProbe) -> None:
    service = restorer(lab, tmp_path, world)
    files = service.files("Documents")
    prepared = service.prepare("Documents", requests_for(files, [p("gone.txt")]), None)
    assert prepared.count(RestoreAction.CREATE) == 1
    assert service.restore(prepared).restored == 1
    assert (tmp_path / "Documents" / "gone.txt").read_text(encoding="utf-8") == "gone"


def test_identical_files_are_left_alone(lab: Session, tmp_path: Path, world: FakeProbe) -> None:
    service = restorer(lab, tmp_path, world)
    files = service.files("Documents")
    prepared = service.prepare("Documents", requests_for(files, [p("Sub/c.txt")]), None)
    assert prepared.count(RestoreAction.IDENTICAL) == 1
    with pytest.raises(NotPossible):
        service.restore(prepared)


def test_a_damaged_copy_is_not_restored(lab: Session, tmp_path: Path, world: FakeProbe) -> None:
    service = restorer(lab, tmp_path, world)
    files = service.files("Documents")
    target = tmp_path / "Out"
    target.mkdir()
    prepared = service.prepare(
        "Documents", requests_for(files, [p("Sub/c.txt"), p("a.txt")]), target
    )
    (tmp_path / "D" / "SyncForge Backups" / "Documents" / "Sub" / "c.txt").write_text(
        "x", encoding="utf-8"
    )  # same size, other content
    result = service.restore(prepared)
    assert not result.done
    assert [name for name, _ in result.problems] == ["Sub/c.txt"]
    assert not (target / "Sub" / "c.txt").exists()
    assert (target / "a.txt").exists()


def test_refusals_write_nothing(lab: Session, tmp_path: Path, world: FakeProbe) -> None:
    service = restorer(lab, tmp_path, world)
    files = service.files("Documents")
    some = requests_for(files, [p("a.txt")])
    with pytest.raises(NotPossible):
        service.prepare("Documents", [], None)
    with pytest.raises(NotPossible):  # on the backup drive itself
        service.prepare("Documents", some, tmp_path / "D" / "Restored")
    with pytest.raises(NotPossible):  # the parent of a new folder must exist
        service.prepare("Documents", some, tmp_path / "No" / "Such")
    (tmp_path / "file").write_text("x", encoding="utf-8")
    with pytest.raises(NotPossible):  # a file has this name
        service.prepare("Documents", some, tmp_path / "file")
    assert not (tmp_path / "D" / "Restored").exists()


def test_the_original_folder_is_never_recreated(
    lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    service = restorer(lab, tmp_path, world)
    files = service.files("Documents")
    for f in (tmp_path / "Documents").rglob("*"):
        if f.is_file():
            f.unlink()
    (tmp_path / "Documents" / "Sub").rmdir()
    (tmp_path / "Documents").rmdir()
    with pytest.raises(NotPossible):
        service.prepare("Documents", requests_for(files, [p("a.txt")]), None)
    assert not (tmp_path / "Documents").exists()


def test_not_enough_space_writes_nothing(lab: Session, tmp_path: Path, world: FakeProbe) -> None:
    service = restorer(lab, tmp_path, world)
    files = service.files("Documents")
    target = service.default_destination("Documents")
    prepared = service.prepare("Documents", requests_for(files, [p("a.txt")]), target)
    from dataclasses import replace

    starved = replace(prepared, plan=replace(prepared.plan, free_bytes=0))
    with pytest.raises(NotPossible):
        service.restore(starved)
    assert not target.exists()
