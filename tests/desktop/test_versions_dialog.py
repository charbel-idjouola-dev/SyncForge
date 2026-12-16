"""Historique des versions, milestone 09 n (UI-18, D09-h)."""

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication
from tests.desktop.test_assistant import Answers
from tests.desktop.test_tray import setup as window_setup
from tests.integration.lab_world import Session
from tests.integration.test_versions import World

from syncforge.interfaces.desktop.versions_dialog import VersionsDialog

pytestmark = pytest.mark.desktop


class Opened(list[Path]):
    def __call__(self, path: Path) -> None:
        self.append(path)


def make(
    world: World, *, answers: Answers | None = None, export_to: Path | None = None
) -> tuple[VersionsDialog, Opened]:
    opened = Opened()
    dialog = VersionsDialog(
        world.versions,
        str(world.docs),
        "lettre.txt",
        world.clock,
        opener=opened,
        chooser=lambda _: export_to,
        confirm=answers or Answers(),
    )
    return dialog, opened


def choose(dialog: VersionsDialog, *rows: int) -> None:
    dialog.tree.clearSelection()
    for row in rows:
        item = dialog.tree.topLevelItem(row)
        assert item is not None
        item.setSelected(True)


def column(dialog: VersionsDialog, index: int) -> list[str]:
    items = [dialog.tree.topLevelItem(i) for i in range(dialog.tree.topLevelItemCount())]
    return [item.text(index) for item in items if item is not None]


def test_versions_are_listed_and_the_newest_is_chosen(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    world.change("bonjour\nmonde\n")
    dialog, _ = make(world)
    assert column(dialog, 1) == ["Actuelle", "Ancienne version"]
    assert column(dialog, 3)[0] == "« KEY » · Sauvegarde"
    assert column(dialog, 4)[0].startswith("intacte")
    assert len(dialog.selected) == 1 and dialog.selected[0].current
    assert dialog.open_button.isEnabled() and not dialog.compare_button.isEnabled()
    assert dialog.detail.text().startswith(
        "Sauvegarde « Documents » — sur le support : SyncForge Backups/Documents/lettre.txt"
    )


def test_open_export_and_location(qapp: QApplication, lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.change("deux")
    target = tmp_path / "export" / "ancienne.txt"
    dialog, opened = make(world, export_to=target)
    choose(dialog, 1)
    dialog.open_button.click()
    assert opened[-1].read_text(encoding="utf-8") == "bonjour"
    assert "n'est pas touchée" in dialog.message.text()
    dialog.export_button.click()
    assert target.read_text(encoding="utf-8") == "bonjour"
    assert dialog.message.text() == f"Version enregistrée : {target}."
    dialog.export_button.click()  # never over it
    assert "existe déjà" in dialog.message.text()
    dialog.location_button.click()
    assert opened[-1].name == "SyncForge Versions"


def test_protect_then_no_longer_after_confirming(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    world.change("deux")
    answers = Answers(False)
    dialog, _ = make(world, answers=answers)
    choose(dialog, 1)
    assert dialog.protect_button.text() == "Protéger"
    dialog.protect_button.click()
    assert column(dialog, 5) == ["", "Oui"] and dialog.selected[0].protected
    assert dialog.protect_button.text() == "Ne plus protéger"
    dialog.protect_button.click()  # Annuler: still protected
    assert column(dialog, 5) == ["", "Oui"] and len(answers.asked) == 1
    answers.yes = True
    dialog.protect_button.click()  # Confirmer
    assert column(dialog, 5) == ["", ""]
    assert dialog.message.text() == "Cette version n'est plus protégée."


def test_two_versions_are_compared(qapp: QApplication, lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.change("un\ndeux\n")
    world.change("un\nDEUX\n")
    dialog, _ = make(world)
    choose(dialog, 0, 1)
    assert dialog.compare_button.isEnabled() and not dialog.open_button.isEnabled()
    dialog.compare_button.click()
    text = dialog.comparison.toPlainText()
    assert "1 ligne ajoutée, 1 ligne retirée" in text
    assert "- deux" in text and "+ DEUX" in text and not dialog.comparison.isHidden()


def test_a_damaged_copy_is_said(qapp: QApplication, lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    (current,) = world.history().versions
    (Path(world.key.mount_point) / current.path_on_drive).write_text("BONJOUR", encoding="utf-8")
    dialog, opened = make(world)
    dialog.open_button.click()
    assert "abîmée" in dialog.message.text() and opened == []


def test_both_pages_open_the_history(qapp: QApplication, tmp_path: Path) -> None:
    window, _, _ = window_setup(qapp, tmp_path)
    window.nav["Données protégées"].click()
    page = window.protected
    assert page.history_button.isEnabled()
    page.history_button.click()
    dialog = window.versions_dialog
    assert dialog is not None and dialog.history.path == "lettre.txt"
    assert len(dialog.history.versions) == 1
    dialog.close()
    window.nav["Restaurer"].click()
    restore = window.restore
    item = restore.tree.topLevelItem(0)
    assert item is not None
    restore.tree.setCurrentItem(item)
    assert restore.history_button.isEnabled()
    restore.history_button.click()
    assert window.versions_dialog is not dialog and window.versions_dialog is not None
    assert window.versions_dialog.history.path == "lettre.txt"
