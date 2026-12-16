"""Restore points in the Restaurer page, milestone 09 o (UI-20 to 24, D09-i)."""

from datetime import timedelta
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from tests.desktop.test_restore_page import Answers, items, new_folder, page_for
from tests.integration.lab_world import FakeProbe, Session, drive

from syncforge.application.first_run import Progress, StopRequest
from syncforge.infrastructure.drive_care import DriveCare
from syncforge.interfaces.cli.lab import OK

pytestmark = pytest.mark.desktop


@pytest.fixture
def world(lab: Session, tmp_path: Path) -> FakeProbe:
    """Two backups an hour apart: rapport.txt changed between them, ancien.txt deleted."""
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    docs = tmp_path / "Documents"
    (docs / "Factures").mkdir(parents=True)
    (docs / "rapport.txt").write_text("v1", encoding="utf-8")
    (docs / "Factures" / "janvier.txt").write_text("janvier", encoding="utf-8")
    (docs / "Factures" / "fevrier.txt").write_text("février", encoding="utf-8")
    (docs / "ancien.txt").write_text("ancien", encoding="utf-8")
    assert lab("enroll", key.mount_point, probe=probe) == OK
    assert lab("backup", str(docs), key.mount_point, probe=probe) == OK
    lab.now += timedelta(hours=1)
    (docs / "rapport.txt").write_text("version 2", encoding="utf-8")
    assert lab("backup", str(docs), key.mount_point, probe=probe) == OK
    (docs / "ancien.txt").unlink()
    return probe


def files_in(folder: Path) -> dict[str, str]:
    return {
        p.relative_to(folder).as_posix(): p.read_text(encoding="utf-8")
        for p in folder.rglob("*")
        if p.is_file()
    }


def test_points_are_listed_and_a_point_shows_its_files_all_ticked(
    qapp: QApplication, lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    page = page_for(lab, tmp_path, world, Answers())
    assert page.point_box.isHidden()
    page.by_point.setChecked(True)
    assert not page.point_box.isHidden() and page.point_box.count() == 2
    assert page.point_box.itemText(0).endswith(" — 4 fichiers")
    page.point_box.setCurrentIndex(1)  # the oldest
    tree = items(page)
    assert {name for name in tree if name.endswith(".txt")} == {
        "rapport.txt",
        "ancien.txt",
        "Factures/janvier.txt",
        "Factures/fevrier.txt",
    }
    assert all(tree[name].checkState(0) is Qt.CheckState.Checked for name in tree if "." in name)
    assert page.restore_button.text() == "Restaurer la sélection (4)"
    assert "4 fichiers à remettre tels qu'ils étaient" in page.point_note.text()
    assert "Point incomplet" not in page.point_note.text()


def test_a_point_is_restored_through_the_simulation_and_the_confirmation(
    qapp: QApplication, lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    answers = Answers()
    page = page_for(lab, tmp_path, world, answers)
    page.by_point.setChecked(True)
    page.point_box.setCurrentIndex(1)
    items(page)["Factures/fevrier.txt"].setCheckState(0, Qt.CheckState.Unchecked)
    page.restore_button.click()
    (title, text) = answers.asked[-1]
    assert title == "Restaurer 3 fichiers ?"
    assert "les fichiers ajoutés depuis ne sont pas touchés, rien n'est supprimé" in text
    target = new_folder(tmp_path, lab)
    assert files_in(target) == {
        "rapport.txt": "v1",
        "ancien.txt": "ancien",
        "Factures/janvier.txt": "janvier",
    }
    assert "3 fichiers restaurés" in page.status.text()
    assert page.by_files.isChecked()  # back to the files


def test_files_added_after_the_point_are_counted_and_never_touched(
    qapp: QApplication, lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    docs = tmp_path / "Documents"
    (docs / "nouveau.txt").write_text("neuf", encoding="utf-8")
    answers = Answers()
    page = page_for(lab, tmp_path, world, answers)
    page.to_original.setChecked(True)
    page.by_point.setChecked(True)
    page.point_box.setCurrentIndex(1)
    assert "1 fichier ajouté depuis : jamais touché(s)" in page.point_note.text()
    page.restore_button.click()
    assert (docs / "nouveau.txt").read_text(encoding="utf-8") == "neuf"
    assert (docs / "rapport.txt").read_text(encoding="utf-8") == "v1"
    assert (docs / "ancien.txt").read_text(encoding="utf-8") == "ancien"


def test_an_incomplete_point_says_which_files(
    qapp: QApplication, lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    answers = Answers(False)
    page = page_for(lab, tmp_path, world, answers)
    page.by_point.setChecked(True)
    page.point_box.setCurrentIndex(1)
    content = page.point_content
    assert content is not None
    (rapport,) = [f for f in content.files if str(f.path) == "rapport.txt"]
    (Path(world.volumes[0].mount_point) / str(rapport.copies[0].copy_path)).unlink()
    (record,) = lab.registry.all_records()
    DriveCare(tmp_path / "lab.sqlite3", world, clock=lambda: lab.now).verify(
        record.volume_id, Progress(), StopRequest()
    )
    page.refresh()
    page.by_point.setChecked(True)
    page.point_box.setCurrentIndex(1)
    assert "Point incomplet : 1 fichier" in page.point_note.text()
    assert "rapport.txt" in page.point_note.text()
    assert "rapport.txt" not in items(page)
    page.restore_button.click()
    assert "1 fichier impossible à restaurer" in answers.asked[-1][1]
