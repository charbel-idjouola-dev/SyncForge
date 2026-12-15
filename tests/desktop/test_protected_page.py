"""Données protégées page, milestone 09 m (UI-10, 11, 12; D09-g)."""

from collections.abc import Callable
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication
from tests.desktop.test_tray import setup as window_setup
from tests.integration.lab_world import Session
from tests.integration.test_protected_data import World

from syncforge.application.protected import Level
from syncforge.domain.enums import SetPolicy
from syncforge.interfaces.desktop import texts
from syncforge.interfaces.desktop.protected_page import ProtectedPage

pytestmark = pytest.mark.desktop


def make_page(
    world: World,
    *,
    copy_now: Callable[[list[str]], object] | None = None,
    go_restore: Callable[[], object] | None = None,
) -> ProtectedPage:
    page = ProtectedPage(world.data, world.clock, copy_now=copy_now, go_restore=go_restore)
    page.refresh()
    return page


def copies(page: ProtectedPage) -> list[str]:
    return [page.copies.item(i).text() for i in range(page.copies.count())]


def row(page: ProtectedPage, index: int = 0) -> list[str]:
    item = page.folder_tree.topLevelItem(index)
    assert item is not None
    return [item.text(c) for c in range(item.columnCount())]


def files(page: ProtectedPage) -> list[tuple[str, str]]:
    return [(f.path, texts.LEVEL[f.level]) for f in page.shown_files]


def test_folders_files_and_copies_are_shown(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    world.protect(SetPolicy.VERSIONED)
    world.protections.add_rule("Documents", "*.tmp")
    (world.docs / "brouillon.tmp").write_text("x", encoding="utf-8")
    (world.docs / "nouveau.txt").write_text("neuf", encoding="utf-8")
    page = make_page(world)
    assert row(page) == ["Documents", "0", "2", "0", "1", "0", "1"]
    assert page.folder_title.text() == "Documents"
    assert "Sauvegarde vers « KEY »" in page.folder_line.text()
    assert "1 fichier exclu par vos règles" in page.folder_line.text()
    assert files(page)[0] == ("nouveau.txt", "Jamais copié")  # most at risk first
    assert page.file_title.text() == "nouveau.txt — Jamais copié"
    assert copies(page) == ["Aucune copie."]
    second = page.file_tree.topLevelItem(1)
    assert second is not None
    page.file_tree.setCurrentItem(second)
    assert page.file_title.text().endswith("— Copie unique")
    assert "un seul support" in page.file_meaning.text()
    (copy,) = copies(page)
    assert copy.startswith("Sauvegarde « Documents » sur « KEY » : à jour, copiée ")
    assert "SyncForge Backups/Documents/" in copy


def test_the_category_filter_and_a_second_drive(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    world.protect(SetPolicy.VERSIONED)
    world.protect(SetPolicy.MIRROR, world.other.mount_point)
    (world.docs / "lettre.txt").write_text("changé", encoding="utf-8")
    page = make_page(world)
    assert row(page)[1:4] == ["1", "0", "1"]  # janvier on two drives, lettre older
    page.level_box.setCurrentText(texts.LEVEL[Level.SEVERAL])
    assert files(page) == [("Factures/janvier.txt", "Plusieurs supports")]
    page.level_box.setCurrentText(texts.LEVEL[Level.DAMAGED])
    assert files(page) == [] and page.file_title.text() == "Choisissez un fichier"


def test_buttons_lead_to_the_pages_that_act(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    world.protect(SetPolicy.VERSIONED)
    copied: list[list[str]] = []
    restored: list[bool] = []
    page = make_page(world, copy_now=copied.append, go_restore=lambda: restored.append(True))
    page.copy_button.click()
    page.restore_button.click()
    assert copied == [["Documents"]] and restored == [True]


def test_nothing_followed_and_a_folder_gone(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    page = make_page(world)
    assert page.folder_tree.isHidden() and not page.empty_note.isHidden()
    assert page.copy_button.isHidden()  # no copy_now given
    world.protect(SetPolicy.VERSIONED)
    world.docs.rename(tmp_path / "Ailleurs")
    page.refresh()
    assert row(page)[0] == "Documents — introuvable sur l'ordinateur"
    assert "n'est plus sur l'ordinateur" in page.folder_line.text()


def test_the_window_has_the_page_and_copies_from_it(qapp: QApplication, tmp_path: Path) -> None:
    window, _, docs = window_setup(qapp, tmp_path)
    window.nav["Données protégées"].click()
    page = window.protected
    assert window.stack.currentWidget() is page and row(page)[0] == "Documents"
    (docs / "lettre.txt").write_text("changé", encoding="utf-8")
    page.refresh()
    assert files(page) == [("lettre.txt", "Copie plus ancienne")]
    page.copy_button.click()
    assert window.stack.currentWidget() is window.home  # the copy is followed on Accueil
    window.nav["Données protégées"].click()
    assert files(page) == [("lettre.txt", "Copie unique")]
    page.restore_button.click()
    assert window.nav["Restaurer"].isChecked()


def test_the_copies_column_counts_every_copy_and_says_its_state(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    """Lab 09 m: a changed file showed "aucun support" while its copy was listed."""
    world = World(tmp_path, lab)
    world.protect(SetPolicy.VERSIONED)
    world.protect(SetPolicy.MIRROR, world.other.mount_point)
    (world.docs / "lettre.txt").write_text("changé", encoding="utf-8")
    (world.docs / "nouveau.txt").write_text("neuf", encoding="utf-8")
    page = make_page(world)
    column = {
        item.text(0): item.text(2)
        for i in range(page.file_tree.topLevelItemCount())
        if (item := page.file_tree.topLevelItem(i)) is not None
    }
    assert column == {
        "nouveau.txt": "aucune copie",
        "lettre.txt": "2 supports, copie plus ancienne",
        "Factures/janvier.txt": "2 supports à jour",
    }
