"""Réglages, milestone 09 k: automatic copies, frequencies, retention, start with Windows."""

from datetime import timedelta
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication
from tests.desktop.test_assistant import Answers
from tests.integration.lab_world import Session
from tests.integration.test_automation import FakeScheduler, FakeStartup, automation, tasks
from tests.integration.test_drive_care import World

from syncforge.application.automation import FOREVER
from syncforge.application.ports.automation import Unavailable
from syncforge.domain.enums import ScheduleKind, SetPolicy
from syncforge.domain.retention import DEFAULT_POLICY
from syncforge.infrastructure.catalog.retention_settings import load_policy
from syncforge.infrastructure.overview import load_overview
from syncforge.infrastructure.run_lock import take_run_lock
from syncforge.interfaces.desktop.background import immediately, locked
from syncforge.interfaces.desktop.home import HomePage
from syncforge.interfaces.desktop.pages import SettingsPage
from syncforge.interfaces.desktop.theme import ThemeChoice

pytestmark = pytest.mark.desktop


def make_page(
    world: World,
    *,
    scheduler: object = None,
    startup: object = None,
    answers: Answers | None = None,
) -> SettingsPage:
    page = SettingsPage(
        ThemeChoice.AUTO,
        lambda _: None,
        automation(world, scheduler, startup),
        confirm=answers or Answers(),
    )
    page.refresh()
    return page


def test_switching_the_automatic_copies_on_and_off(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab, SetPolicy.VERSIONED, SetPolicy.MIRROR)
    scheduler = FakeScheduler()
    answers = Answers(yes=False)
    page = make_page(world, scheduler=scheduler, answers=answers)
    assert page.automatic_text.text().startswith("Désactivées.")
    assert page.automatic_button.text() == "Activer les copies automatiques"
    assert page.frequency_boxes["Documents"].currentText() == "À la main"
    assert "servent quand les copies automatiques sont activées" in page.frequency_hint.text()
    page.automatic_button.click()
    (asked,) = answers.asked
    assert "toutes les 6 heures et à l'ouverture de session" in asked
    assert "Copiés chaque jour : Documents, Documents mirror." in asked
    assert "Clés vérifiées chaque semaine : KEY." in asked
    assert not scheduler.registered and tasks(lab) == []  # Annuler: nothing changed
    answers.yes = True
    page.automatic_button.click()
    assert scheduler.registered and len(tasks(lab)) == 3
    assert page.message.text().startswith("Copies automatiques activées")
    assert page.automatic_text.text().startswith("Activées.")
    assert page.automatic_button.text() == "Désactiver les copies automatiques"
    assert page.frequency_boxes["Documents"].currentText() == "Chaque jour"
    page.automatic_button.click()
    assert "Les fréquences choisies sont gardées" in answers.asked[-1]
    assert not scheduler.registered and len(tasks(lab)) == 3
    assert page.automatic_button.text() == "Activer les copies automatiques"


def test_a_refusal_of_windows_is_said(qapp: QApplication, lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    page = make_page(world, scheduler=FakeScheduler(refuse=True))
    page.automatic_button.click()
    assert page.message.text() == "Windows a refusé de créer la tâche automatique."
    assert page.message.objectName() == "warning" and tasks(lab) == []


def test_the_frequency_of_a_folder(qapp: QApplication, lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    page = make_page(world)
    box = page.frequency_boxes["Documents"]
    assert [box.itemText(i) for i in range(box.count())] == [
        "Toutes les 6 heures",
        "Chaque jour",
        "Chaque semaine",
        "À la main",
    ]
    box.activated.emit(0)
    assert tasks(lab) == [(ScheduleKind.BACKUP, timedelta(hours=6))]
    assert "copié toutes les 6 heures" in page.message.text()
    page.frequency_boxes["Documents"].activated.emit(3)
    assert tasks(lab) == []
    assert page.message.text() == "« Documents » : copié à la main seulement."


def test_the_retention_rules(qapp: QApplication, lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    page = make_page(world)
    shown = [b.currentText() for b in (page.keep_all_box, page.daily_box, page.weekly_box)]
    assert shown == ["7 jours", "30 jours", "12 mois"]
    page.weekly_box.setCurrentIndex(3)
    page.weekly_box.activated.emit(3)
    assert load_policy(lab.catalog).weekly == FOREVER
    assert "Rien n'est supprimé maintenant" in page.message.text()
    page.keep_all_box.setCurrentIndex(3)
    page.keep_all_box.activated.emit(3)
    policy = load_policy(lab.catalog)
    assert (policy.keep_all, policy.daily) == (timedelta(days=30), timedelta(days=30))
    assert page.weekly_box.currentText() == "toujours"  # after the refresh
    page.keep_all_box.setCurrentIndex(1)
    page.weekly_box.setCurrentIndex(1)
    page.save_rules()
    assert load_policy(lab.catalog) == DEFAULT_POLICY


def test_start_with_windows(qapp: QApplication, lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    startup = FakeStartup()
    page = make_page(world, startup=startup)
    assert page.startup_box.isEnabled() and not page.startup_box.isChecked()
    page.startup_box.click()
    assert startup.on and page.message.text().startswith("SyncForge démarrera avec Windows")
    page.startup_box.click()
    assert not startup.on and page.message.text() == "SyncForge ne démarrera plus avec Windows."


def test_without_windows(qapp: QApplication, lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    page = make_page(world, scheduler=Unavailable(), startup=Unavailable())
    assert page.automatic_text.text() == "Les copies automatiques demandent Windows."
    assert not page.automatic_button.isEnabled() and not page.startup_box.isEnabled()
    assert page.startup_hint.text() == "Le démarrage avec Windows demande Windows."


def test_a_copy_waits_for_the_automatic_pass(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    folder = tmp_path / "app"
    home = HomePage(
        lambda: load_overview(lab.catalog, world.probe, lab.now),
        lambda: lab.now,
        protections=world.protections,
        run=locked(immediately, folder),
    )
    home.refresh()
    lock = take_run_lock(folder, lab.now.now(lab.now.tzinfo))
    assert lock is not None
    (world.docs / "lettre.txt").write_text("bonjour v2", encoding="utf-8")
    home.run_buttons["Documents"].click()
    assert "Un passage automatique de SyncForge est en cours" in home.result_text.text()
    copy = world.root / "SyncForge Backups" / "Documents" / "lettre.txt"
    assert copy.read_text(encoding="utf-8") == "bonjour"
    lock.unlink()
    home.run_buttons["Documents"].click()
    assert copy.read_text(encoding="utf-8") == "bonjour v2"
