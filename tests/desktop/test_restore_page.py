"""The Restaurer page: browse, choose, confirm, restore."""

from collections.abc import Callable
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QTreeWidgetItem
from tests.integration.lab_world import FakeProbe, Session, drive

from syncforge.infrastructure.restoring import Restorer
from syncforge.interfaces.cli.lab import OK
from syncforge.interfaces.desktop.background import Done, immediately
from syncforge.interfaces.desktop.restore_page import RestorePage

pytestmark = pytest.mark.desktop


class Answers:
    def __init__(self, yes: bool = True) -> None:
        self.yes = yes
        self.asked: list[tuple[str, str]] = []

    def __call__(self, title: str, text: str) -> bool:
        self.asked.append((title, text))
        return self.yes


@pytest.fixture
def world(lab: Session, tmp_path: Path) -> FakeProbe:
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
    (docs / "rapport.txt").write_text("version 2", encoding="utf-8")
    assert lab("backup", str(docs), key.mount_point, probe=probe) == OK
    (docs / "ancien.txt").unlink()
    return probe


def page_for(
    lab: Session,
    tmp_path: Path,
    probe: FakeProbe,
    answers: Answers,
    *,
    run: Callable[[Callable[[], object], Done], None] = immediately,
    chooser: Callable[[Path], Path | None] = lambda _: None,
    opened: list[Path] | None = None,
) -> RestorePage:
    service = Restorer(
        tmp_path / "lab.sqlite3",
        probe,
        protection_root=tmp_path / "protection",
        clock=lambda: lab.now,
    )
    page = RestorePage(
        service,
        run,
        lambda: lab.now,
        confirm=answers,
        chooser=chooser,
        opener=(opened.append if opened is not None else lambda _: None),
    )
    page.refresh()
    return page


def items(page: RestorePage) -> dict[str, QTreeWidgetItem]:
    found: dict[str, QTreeWidgetItem] = {}

    def walk(item: QTreeWidgetItem | None, prefix: str) -> None:
        assert item is not None
        name = f"{prefix}{item.text(0)}"
        found[name] = item
        for index in range(item.childCount()):
            walk(item.child(index), f"{name}/")

    for index in range(page.tree.topLevelItemCount()):
        walk(page.tree.topLevelItem(index), "")
    return found


def tick(page: RestorePage, name: str) -> None:
    items(page)[name].setCheckState(0, Qt.CheckState.Checked)


def labels(page: RestorePage) -> list[str]:
    return [w.text() for w in page.findChildren(QLabel) if w.isVisibleTo(page)]


def new_folder(tmp_path: Path, lab: Session) -> Path:
    return tmp_path / f"Documents (restauré le {lab.now:%Y-%m-%d})"


def test_the_backup_as_a_tree(
    qapp: QApplication, lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    page = page_for(lab, tmp_path, world, Answers())
    assert page.backup_box.currentText() == "Documents — Sauvegarde, clé « KEY »"
    tree = items(page)
    assert set(tree) == {
        "Factures",
        "Factures/janvier.txt",
        "Factures/fevrier.txt",
        "rapport.txt",
        "ancien.txt",
    }
    assert tree["ancien.txt"].text(3) == "supprimé"
    assert tree["rapport.txt"].text(3) == "présent"
    assert page.new_path.text() == str(new_folder(tmp_path, lab))
    assert not page.restore_button.isEnabled()


def test_a_folder_ticks_its_files(
    qapp: QApplication, lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    page = page_for(lab, tmp_path, world, Answers())
    tick(page, "Factures")
    assert page.restore_button.text() == "Restaurer la sélection (2)"
    assert page.restore_button.isEnabled()
    items(page)["Factures/janvier.txt"].setCheckState(0, Qt.CheckState.Unchecked)
    assert items(page)["Factures"].checkState(0) is Qt.CheckState.PartiallyChecked
    assert page.restore_button.text() == "Restaurer la sélection (1)"


def test_search_and_deleted_filter_keep_the_ticks(
    qapp: QApplication, lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    page = page_for(lab, tmp_path, world, Answers())
    tick(page, "rapport.txt")
    page.search.setText("JANV")
    assert set(items(page)) == {"Factures", "Factures/janvier.txt"}
    assert page.found.text() == "1 sur 4 fichiers"
    page.search.setText("")
    page.deleted_only.setChecked(True)
    assert set(items(page)) == {"ancien.txt"}
    page.deleted_only.setChecked(False)
    assert items(page)["rapport.txt"].checkState(0) is Qt.CheckState.Checked
    assert page.restore_button.text() == "Restaurer la sélection (1)"


def test_restore_into_the_new_folder(
    qapp: QApplication, lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    answers = Answers()
    opened: list[Path] = []
    page = page_for(lab, tmp_path, world, answers, opened=opened)
    tick(page, "Factures")
    tick(page, "ancien.txt")
    page.restore_button.click()
    title, text = answers.asked[0]
    target = new_folder(tmp_path, lab)
    assert title == "Restaurer 3 fichiers ?"
    assert str(target) in text and "Ce nouveau dossier sera créé." in text
    assert "• ancien.txt" in text and "3 fichiers créés" in text
    assert (target / "Factures" / "fevrier.txt").read_text(encoding="utf-8") == "février"
    assert (target / "ancien.txt").read_text(encoding="utf-8") == "ancien"
    assert not (tmp_path / "Documents" / "ancien.txt").exists()  # the original is untouched
    assert f"3 fichiers restaurés dans {target}." in labels(page)
    assert page.open_button.isVisibleTo(page)
    page.open_button.click()
    assert opened == [target]


def test_cancel_writes_nothing(
    qapp: QApplication, lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    answers = Answers(yes=False)
    page = page_for(lab, tmp_path, world, answers)
    tick(page, "rapport.txt")
    page.restore_button.click()
    assert len(answers.asked) == 1
    assert not new_folder(tmp_path, lab).exists()


def test_an_older_version_to_the_original_place(
    qapp: QApplication, lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    answers = Answers()
    page = page_for(lab, tmp_path, world, answers)
    page.tree.setCurrentItem(items(page)["rapport.txt"])
    assert page.versions_title.text() == "Versions de rapport.txt"
    assert page.versions.count() == 2
    assert page.versions.item(0).text().endswith("dernière copie")
    assert not page.version_button.isEnabled()
    page.versions.setCurrentRow(1)  # the older one
    page.to_original.setChecked(True)
    page.version_button.click()
    text = answers.asked[0][1]
    assert "1 fichier remplacé" in text and "mise à l'abri" in text
    assert (tmp_path / "Documents" / "rapport.txt").read_text(encoding="utf-8") == "v1"
    shown = " ".join(labels(page))
    assert "Les fichiers remplacés sont gardés dans" in shown
    kept = list((tmp_path / "protection").rglob("rapport.txt"))
    assert [k.read_text(encoding="utf-8") for k in kept] == ["version 2"]


def test_identical_files_are_reported_not_rewritten(
    qapp: QApplication, lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    answers = Answers()
    page = page_for(lab, tmp_path, world, answers)
    page.to_original.setChecked(True)
    tick(page, "Factures/janvier.txt")
    page.restore_button.click()
    assert answers.asked == []
    assert any("déjà identiques" in t for t in labels(page))


def test_another_folder_can_be_chosen(
    qapp: QApplication, lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    elsewhere = tmp_path / "Ailleurs"
    elsewhere.mkdir()
    answers = Answers()
    page = page_for(lab, tmp_path, world, answers, chooser=lambda _: elsewhere)
    page.to_original.setChecked(True)
    page.change_button.click()
    assert page.to_new.isChecked() and page.new_path.text() == str(elsewhere)
    tick(page, "rapport.txt")
    page.restore_button.click()
    assert "Ce nouveau dossier sera créé." not in answers.asked[0][1]
    assert (elsewhere / "rapport.txt").read_text(encoding="utf-8") == "version 2"


def test_the_drive_is_needed_to_restore(
    qapp: QApplication, lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    page = page_for(lab, tmp_path, FakeProbe(), Answers())
    assert len(items(page)) == 5  # browsing works without the drive
    assert any(t.startswith("Branchez la clé « KEY » pour restaurer.") for t in labels(page))
    tick(page, "rapport.txt")
    assert not page.restore_button.isEnabled()
    page.tree.setCurrentItem(items(page)["rapport.txt"])
    page.versions.setCurrentRow(0)
    assert not page.version_button.isEnabled()


def test_everything_waits_while_restoring(
    qapp: QApplication, lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    pending: list[tuple[Callable[[], object], Done]] = []
    page = page_for(
        lab, tmp_path, world, Answers(), run=lambda work, done: pending.append((work, done))
    )
    tick(page, "rapport.txt")
    page.restore_button.click()
    assert page.busy and not page.tree.isEnabled()
    assert not page.restore_button.isEnabled() and not page.refresh_button.isEnabled()
    assert "En cours… Ne débranchez pas la clé." in labels(page)
    work, done = pending.pop()
    done(work())  # the plan; the confirmation then starts the restore
    work, done = pending.pop()
    done(work())
    assert not page.busy and page.tree.isEnabled()
    assert (new_folder(tmp_path, lab) / "rapport.txt").exists()


def test_a_refusal_is_reported(
    qapp: QApplication, lab: Session, tmp_path: Path, world: FakeProbe
) -> None:
    page = page_for(lab, tmp_path, world, Answers())
    page.to_original.setChecked(True)
    tick(page, "rapport.txt")
    for f in sorted((tmp_path / "Documents").rglob("*"), reverse=True):
        f.unlink() if f.is_file() else f.rmdir()
    (tmp_path / "Documents").rmdir()
    page.restore_button.click()
    assert any(t.startswith("Rien n'a été restauré :") for t in labels(page))
    assert not (tmp_path / "Documents").exists()


def test_no_backup_yet(qapp: QApplication, lab: Session, tmp_path: Path) -> None:
    page = page_for(lab, tmp_path, FakeProbe(), Answers())
    assert "Aucune sauvegarde ni miroir pour l'instant." in labels(page)
    assert page.tree.topLevelItemCount() == 0
