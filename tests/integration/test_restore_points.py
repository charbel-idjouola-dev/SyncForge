"""Restore points (milestone 09 o, D08.9, D09-i)."""

from datetime import timedelta
from pathlib import Path

import pytest
from tests.integration.lab_world import Session
from tests.integration.test_protected_data import World as ProtectedWorld

from syncforge.application.first_run import Progress, StopRequest
from syncforge.application.restore import requests_for
from syncforge.domain.enums import SetPolicy
from syncforge.infrastructure.drive_care import DriveCare
from syncforge.infrastructure.restoring import NotPossible, Restorer

pytestmark = pytest.mark.integration


class World(ProtectedWorld):
    def __init__(self, tmp_path: Path, lab: Session, policy: SetPolicy = SetPolicy.VERSIONED):
        super().__init__(tmp_path, lab)
        self.protect(policy)
        self.name = "Documents" if policy is SetPolicy.VERSIONED else "Documents mirror"
        self.restorer = Restorer(
            self.catalog_path,
            self.probe,
            protection_root=tmp_path / "protection",
            clock=self.clock,
        )

    def write(self, name: str, text: str) -> None:
        (self.docs / name).write_bytes(text.encode())

    def copy(self) -> None:
        self.lab.now += timedelta(hours=1)
        assert self.protections.run_now(self.name, Progress(), StopRequest()).done


def contents(folder: Path) -> dict[str, str]:
    return {
        p.relative_to(folder).as_posix(): p.read_text(encoding="utf-8")
        for p in folder.rglob("*")
        if p.is_file()
    }


def test_each_pass_is_a_point_with_the_files_of_that_moment(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.write("lettre.txt", "deuxième")
    world.copy()
    world.write("nouveau.txt", "neuf")
    world.copy()
    points = world.restorer.points("Documents")
    assert [p.files for p in points] == [3, 2, 2]  # most recent first
    assert points[0].at > points[1].at > points[2].at
    first = world.restorer.point("Documents", points[2].id)
    assert {str(f.path) for f in first.files} == {"lettre.txt", "Factures/janvier.txt"}
    assert first.complete and first.newer == 1  # nouveau.txt came after
    (lettre,) = [f for f in first.files if str(f.path) == "lettre.txt"]
    (copy,) = lettre.copies
    assert copy.size_bytes == len("bonjour")


def test_a_point_restored_in_a_new_folder_is_the_folder_of_that_moment(
    lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    world.write("lettre.txt", "deuxième")
    world.copy()
    world.write("nouveau.txt", "neuf")
    (world.docs / "Factures" / "janvier.txt").unlink()  # deleted from the computer later
    world.copy()
    oldest = world.restorer.points("Documents")[-1]
    content = world.restorer.point("Documents", oldest.id)
    target = tmp_path / "Le 1er point"
    chosen = [f.path for f in content.files]
    prepared = world.restorer.prepare("Documents", requests_for(content.files, chosen), target)
    assert world.restorer.restore(prepared).done
    assert contents(target) == {"lettre.txt": "bonjour", "Factures/janvier.txt": "janvier!"}


def test_at_the_original_place_nothing_is_deleted(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    oldest = world.restorer.points("Documents")[-1]
    world.write("lettre.txt", "deuxième")
    world.write("nouveau.txt", "neuf")
    world.copy()
    content = world.restorer.point("Documents", oldest.id)
    chosen = [f.path for f in content.files]
    prepared = world.restorer.prepare("Documents", requests_for(content.files, chosen), None)
    assert world.restorer.restore(prepared).done
    now = contents(world.docs)
    assert now["lettre.txt"] == "bonjour" and now["nouveau.txt"] == "neuf"  # kept
    protected = contents(tmp_path / "protection")
    assert "deuxième" in protected.values()  # the replaced file was put aside first


def test_a_version_gone_makes_the_point_incomplete(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    oldest = world.restorer.points("Documents")[-1]
    world.write("lettre.txt", "deuxième")
    world.copy()
    content = world.restorer.point("Documents", oldest.id)
    (old,) = [f for f in content.files if str(f.path) == "lettre.txt"]
    (Path(world.key.mount_point) / str(old.copies[0].copy_path)).unlink()
    (record,) = [r for r in lab.registry.all_records() if r.label == "KEY"]
    DriveCare(world.catalog_path, world.probe, clock=world.clock).verify(
        record.volume_id, Progress(), StopRequest()
    )
    again = world.restorer.point("Documents", oldest.id)
    assert again.unavailable == ("lettre.txt",) and not again.complete
    assert [str(f.path) for f in again.files] == ["Factures/janvier.txt"]


def test_files_deleted_before_a_pass_are_not_in_its_point(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    (world.docs / "lettre.txt").unlink()
    world.copy()
    latest = world.restorer.points("Documents")[0]
    content = world.restorer.point("Documents", latest.id)
    assert [str(f.path) for f in content.files] == ["Factures/janvier.txt"]


def test_excluded_files_are_not_counted_as_added(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.protections.add_rule("Documents", "*.tmp")
    world.write("brouillon.tmp", "x")
    latest = world.restorer.points("Documents")[0]
    assert world.restorer.point("Documents", latest.id).newer == 0


def test_a_mirror_has_points_too(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab, SetPolicy.MIRROR)
    world.write("lettre.txt", "deuxième")
    world.copy()
    oldest = world.restorer.points("Documents mirror")[-1]
    content = world.restorer.point("Documents mirror", oldest.id)
    (lettre,) = [f for f in content.files if str(f.path) == "lettre.txt"]
    assert lettre.copies[0].size_bytes == len("bonjour")


def test_an_unknown_point_is_refused(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    with pytest.raises(NotPossible):
        world.restorer.point("Documents", "00000000-0000-0000-0000-000000000000")


def test_a_stopped_pass_is_not_a_point(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.write("lettre.txt", "deuxième")
    lab.now += timedelta(hours=1)
    stop = StopRequest()
    stop.request()
    world.protections.run_now("Documents", Progress(), stop)
    assert len(world.restorer.points("Documents")) == 1
