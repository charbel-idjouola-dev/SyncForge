"""Supports page, milestone 09 j: check now, automatic check, clean up, rename."""

from datetime import timedelta
from pathlib import Path

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel
from tests.desktop.test_assistant import Answers, Later
from tests.desktop.test_tray import setup as tray_setup
from tests.integration.lab_world import FakeProbe, Session
from tests.integration.test_drive_care import World, aged, backup_copy

from syncforge.infrastructure.drive_care import DriveCare
from syncforge.infrastructure.drives import load_drives
from syncforge.interfaces.desktop.background import Runner, immediately
from syncforge.interfaces.desktop.drives_page import DrivesPage
from syncforge.interfaces.desktop.window import PAGES

pytestmark = pytest.mark.desktop


def make_page(
    lab: Session,
    world: World,
    *,
    plugged: bool = True,
    run: Runner = immediately,
    other_work: bool = False,
) -> DrivesPage:
    probe = world.probe if plugged else FakeProbe()
    page = DrivesPage(
        lambda: load_drives(lab.catalog, probe, lab.now),
        lambda: lab.now,
        care=DriveCare(world.catalog_path, probe, clock=world.clock),
        run=run,
        other_work=lambda: other_work,
    )
    page.refresh()
    return page


def labels(page: DrivesPage) -> list[str]:
    return [child.text() for child in page.findChildren(QLabel) if child.isVisibleTo(page)]


def test_check_now_shows_its_outcome(qapp: QApplication, lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    page = make_page(lab, world)
    (button,) = page.check_buttons.values()
    assert button.isEnabled() and page.cleanup_buttons[world.volume_id].isEnabled() is False
    backup_copy(world, "lettre.txt").write_text("BONJOUR", encoding="utf-8")
    button.click()
    text = page.result_text.text()
    assert text.startswith("Vérification de « KEY » terminée : 1 copie relue et intacte.")
    assert "1 copie abîmée ou manquante" in text and "lettre.txt : abîmée" in text
    assert "Rien n'a été supprimé" in text
    assert page.busy is None and page.run_box.isHidden()
    assert any("1 copie abîmée ou manquante" in t for t in labels(page))  # the card, refreshed


def test_a_check_in_progress_can_be_stopped(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    later = Later()
    world = World(tmp_path, lab)
    page = make_page(lab, world, run=later)
    page.check_buttons[world.volume_id].click()
    assert page.busy is not None and not page.run_box.isHidden()
    assert "Vérification de « KEY » en cours" in page.run_text.text()
    assert not page.check_buttons[world.volume_id].isEnabled()
    assert not page.rename_buttons[world.volume_id].isEnabled()
    assert not page.refresh_button.isEnabled()
    page.stop_button.click()
    assert "arrêt demandé" in page.run_text.text() and not page.stop_button.isEnabled()
    later.finish()
    assert page.result_text.text().startswith("Vérification de « KEY » arrêtée")
    assert page.busy is None and page.check_buttons[world.volume_id].isEnabled()


def test_unplugged_the_drive_can_be_renamed_and_its_check_set(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    page = make_page(lab, world, plugged=False)
    volume = world.volume_id
    assert not page.check_buttons[volume].isEnabled()
    assert not page.cleanup_buttons[volume].isEnabled()
    assert "Branchez ce support" in page.check_buttons[volume].toolTip()
    assert page.rename_buttons[volume].isEnabled()
    box = page.check_boxes[volume]
    assert box.isEnabled() and box.currentText() == "Jamais"
    assert [box.itemText(i) for i in range(box.count())] == [
        "Chaque jour",
        "Chaque semaine",
        "Chaque mois",
        "Jamais",
    ]
    box.setCurrentIndex(1)
    box.activated.emit(1)
    assert world.verify_tasks() == [(timedelta(days=7), None)]
    assert "vérifié automatiquement chaque semaine" in page.result_text.text()
    assert page.check_boxes[volume].currentText() == "Chaque semaine"  # after the refresh
    page.check_boxes[volume].activated.emit(3)
    assert world.verify_tasks() == []
    assert "ne sera plus vérifié automatiquement" in page.result_text.text()


def test_a_period_set_by_the_lab_is_kept_in_the_list(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    world.care.set_check_every(world.volume_id, timedelta(days=3))
    box = make_page(lab, world).check_boxes[world.volume_id]
    assert box.currentText() == "Tous les 3 jours" and box.count() == 5


def test_clean_up_shows_the_list_and_deletes_only_when_confirmed(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    aged(world)
    versions = world.root / "SyncForge Backups" / "Documents" / "SyncForge Versions"
    page = make_page(lab, world)
    button = page.cleanup_buttons[world.volume_id]
    assert button.isEnabled()
    button.click()
    dialog = page.cleanup_dialog
    assert dialog is not None and dialog.version_list.count() == 2
    assert "permettent de supprimer 2 anciennes versions (17 octets)" in dialog.summary.text()
    assert dialog.cancel_button.isDefault() and not dialog.delete_button.isDefault()
    assert dialog.delete_button.isEnabled()
    dialog.cancel_button.click()
    assert len(list(versions.rglob("lettre*"))) == 2  # Annuler: nothing deleted
    button.click()
    dialog = page.cleanup_dialog
    assert dialog is not None
    dialog.delete_button.click()
    assert list(versions.rglob("lettre*")) == []
    assert page.result_text.text().startswith(
        "Nettoyage de « KEY » : 2 anciennes versions supprimées, 17 octets libérés."
    )
    assert not page.cleanup_buttons[world.volume_id].isEnabled()  # nothing left to clean
    assert "Rien à nettoyer : les règles gardent toutes les versions." in labels(page)


def test_rename_refuses_a_bad_name_then_shows_the_new_one(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    page = make_page(lab, world)
    page.rename_buttons[world.volume_id].click()
    dialog = page.rename_dialog
    assert dialog is not None and dialog.field.text() == "KEY"
    dialog.field.setText("   ")
    dialog.rename_button.click()
    assert dialog.message.text() == "Le nom ne peut pas être vide." and dialog.isVisible()
    dialog.field.setText("Clé bleue")
    dialog.rename_button.click()
    assert not dialog.isVisible()
    assert "« Clé bleue »" in labels(page)
    assert "s'appelle maintenant « Clé bleue »" in page.result_text.text()


def test_nothing_starts_while_another_operation_runs(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    aged(world)
    page = make_page(lab, world, other_work=True)
    assert not page.check_buttons[world.volume_id].isEnabled()
    assert not page.cleanup_buttons[world.volume_id].isEnabled()
    page.verify(world.volume_id)
    page.clean(world.volume_id)
    assert page.busy is None and page.cleanup_dialog is None
    assert "Une autre opération est en cours" in page.result_text.text()


def test_quit_during_a_check_stops_it_then_quits(qapp: QApplication, tmp_path: Path) -> None:
    later = Later()
    answers = Answers(yes=True)
    window, quit_app, _ = tray_setup(qapp, tmp_path, run=later, answers=answers)
    window.show_page(PAGES.index("Supports"))
    (volume,) = window.drives.check_buttons
    window.drives.check_buttons[volume].click()
    assert window.busy and window.drives.busy is not None
    assert window.tray is not None
    window.tray.quit_action.trigger()
    assert "Une vérification est en cours" in answers.asked[0]
    assert quit_app.calls == 0
    later.finish()
    QTest.qWait(400)
    assert quit_app.calls == 1 and not window.busy
    assert "arrêtée" in window.drives.result_text.text()
