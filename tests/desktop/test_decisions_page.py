"""The Décisions page, the first that acts: confirm first, then the same protections."""

from collections.abc import Callable
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QPushButton
from tests.integration.lab_world import FakeProbe, Session, drive

from syncforge.infrastructure.decisions import Decisions
from syncforge.interfaces.cli.lab import OK
from syncforge.interfaces.desktop.background import Done, immediately
from syncforge.interfaces.desktop.decisions_page import DecisionsPage

pytestmark = pytest.mark.desktop


class Answers:
    """Stands for the confirmation window: records what was asked, answers ``yes``."""

    def __init__(self, yes: bool = True) -> None:
        self.yes = yes
        self.asked: list[tuple[str, str]] = []

    def __call__(self, title: str, text: str) -> bool:
        self.asked.append((title, text))
        return self.yes


def page_for(
    lab: Session,
    tmp_path: Path,
    probe: FakeProbe,
    answers: Answers,
    *,
    run: Callable[[Callable[[], object], Done], None] = immediately,
    opened: list[Path] | None = None,
    told: list[tuple[str, int]] | None = None,
) -> DecisionsPage:
    service = Decisions(
        tmp_path / "lab.sqlite3", probe, pc_store=tmp_path / "store", clock=lambda: lab.now
    )
    page = DecisionsPage(
        service,
        run,
        lambda: lab.now,
        confirm=answers,
        opener=(opened.append if opened is not None else lambda _: None),
        copies=tmp_path / "copies",
        on_deletions=(lambda name, count: told.append((name, count))) if told is not None else None,
    )
    page.refresh()
    return page


def button(page: DecisionsPage, text: str) -> QPushButton:
    found = [b for b in page.findChildren(QPushButton) if b.text().startswith(text)]
    assert found, f"no button {text!r}"
    return found[0]


def labels(page: DecisionsPage) -> list[str]:
    return [w.text() for w in page.findChildren(QLabel) if w.isVisibleTo(page)]


@pytest.fixture
def conflict(lab: Session, tmp_path: Path) -> FakeProbe:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    work = tmp_path / "Work"
    work.mkdir()
    (work / "agenda.txt").write_text("one", encoding="utf-8")
    assert lab("enroll", key.mount_point, probe=probe) == OK
    assert lab("sync", str(work), key.mount_point, probe=probe) == OK
    (work / "agenda.txt").write_text("version PC", encoding="utf-8")
    (tmp_path / "D" / "SyncForge Sync" / "Work" / "agenda.txt").write_text(
        "version clé", encoding="utf-8"
    )
    assert lab("sync", str(work), key.mount_point, probe=probe) == OK
    return probe


def test_a_conflict_with_both_versions(
    qapp: QApplication, lab: Session, tmp_path: Path, conflict: FakeProbe
) -> None:
    page = page_for(lab, tmp_path, conflict, Answers())
    shown = labels(page)
    assert "agenda.txt" in shown and "Dans « Work sync »" in shown
    assert "Sur ce PC" in shown and "Sur la clé « KEY »" in shown
    assert "10 octets" in shown and "12 octets" in shown
    for text in ("Garder la version du PC", "Garder la version de la clé", "Garder les deux"):
        assert button(page, text).isEnabled()


def test_cancel_changes_nothing(
    qapp: QApplication, lab: Session, tmp_path: Path, conflict: FakeProbe
) -> None:
    answers = Answers(yes=False)
    page = page_for(lab, tmp_path, conflict, answers)
    button(page, "Garder la version du PC").click()
    assert len(answers.asked) == 1
    assert (tmp_path / "D" / "SyncForge Sync" / "Work" / "agenda.txt").read_text(
        encoding="utf-8"
    ) == "version clé"
    assert "agenda.txt" in labels(page)


def test_keep_the_computer_version(
    qapp: QApplication, lab: Session, tmp_path: Path, conflict: FakeProbe
) -> None:
    answers = Answers()
    page = page_for(lab, tmp_path, conflict, answers)
    button(page, "Garder la version du PC").click()
    title, text = answers.asked[0]
    assert title == "Conflit sur agenda.txt"
    assert "SyncForge Versions" in text
    assert (tmp_path / "D" / "SyncForge Sync" / "Work" / "agenda.txt").read_text(
        encoding="utf-8"
    ) == "version PC"
    assert "Conflit sur agenda.txt réglé." in labels(page)
    assert "Aucun conflit." in labels(page)


def test_keep_both_announces_the_new_name(
    qapp: QApplication, lab: Session, tmp_path: Path, conflict: FakeProbe
) -> None:
    answers = Answers()
    page = page_for(lab, tmp_path, conflict, answers)
    button(page, "Garder les deux").click()
    expected = f"agenda (key {lab.now:%Y-%m-%d}).txt"
    assert f"« {expected} »" in answers.asked[0][1]
    assert (tmp_path / "Work" / expected).read_text(encoding="utf-8") == "version clé"
    assert any(expected in text for text in labels(page))


def test_an_away_drive_cannot_be_decided(
    qapp: QApplication, lab: Session, tmp_path: Path, conflict: FakeProbe
) -> None:
    page = page_for(lab, tmp_path, FakeProbe(), Answers())
    assert "Branchez la clé « KEY » pour trancher." in labels(page)
    assert "clé débranchée" in labels(page)
    assert not button(page, "Garder la version du PC").isEnabled()
    assert not button(page, "Chercher les suppressions").isEnabled()


def test_opening_a_copy(
    qapp: QApplication, lab: Session, tmp_path: Path, conflict: FakeProbe
) -> None:
    opened: list[Path] = []
    page = page_for(lab, tmp_path, conflict, Answers(), opened=opened)
    copies = [b for b in page.findChildren(QPushButton) if b.text() == "Ouvrir une copie"]
    copies[1].click()
    (copy,) = opened
    assert copy.read_text(encoding="utf-8") == "version clé"
    assert copy.is_relative_to(tmp_path / "copies")


@pytest.fixture
def mirror(lab: Session, tmp_path: Path) -> FakeProbe:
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
    return probe


def test_deletions_only_the_ticked_ones(
    qapp: QApplication, lab: Session, tmp_path: Path, mirror: FakeProbe
) -> None:
    answers = Answers()
    page = page_for(lab, tmp_path, mirror, answers)
    button(page, "Chercher les suppressions").click()
    boxes = {b.text().split()[0]: b for b in page.findChildren(QCheckBox)}
    assert set(boxes) == {"a.jpg", "b.jpg"}
    assert all(b.isChecked() for b in boxes.values())
    assert button(page, "Envoyer à la corbeille").text() == "Envoyer à la corbeille (2)"
    boxes["b.jpg"].setChecked(False)
    send = button(page, "Envoyer à la corbeille")
    assert send.text() == "Envoyer à la corbeille (1)"
    send.click()
    title, text = answers.asked[0]
    assert title == "Envoyer 1 fichier à la corbeille (Photos mirror) ?"
    assert "• a.jpg" in text and "b.jpg" not in text.split("\n\n")[0]
    assert "SyncForge Trash" in text and "1 fichier non coché" in text
    mirrored = tmp_path / "D" / "SyncForge Mirrors" / "Photos"
    assert not (mirrored / "a.jpg").exists()
    assert (mirrored / "b.jpg").exists()
    assert any("1 fichier envoyé à la corbeille" in t for t in labels(page))


def test_nothing_ticked_nothing_sent(
    qapp: QApplication, lab: Session, tmp_path: Path, mirror: FakeProbe
) -> None:
    answers = Answers()
    page = page_for(lab, tmp_path, mirror, answers)
    button(page, "Chercher les suppressions").click()
    for box in page.findChildren(QCheckBox):
        box.setChecked(False)
    send = button(page, "Envoyer à la corbeille")
    assert not send.isEnabled()
    send.click()
    assert answers.asked == []


def test_buttons_wait_while_working(
    qapp: QApplication, lab: Session, tmp_path: Path, conflict: FakeProbe
) -> None:
    pending: list[tuple[Callable[[], object], Done]] = []
    page = page_for(
        lab, tmp_path, conflict, Answers(), run=lambda work, done: pending.append((work, done))
    )
    button(page, "Garder la version du PC").click()
    assert page.busy
    assert "En cours… Ne débranchez pas la clé." in labels(page)
    assert not any(b.isEnabled() for b in page.findChildren(QPushButton))
    work, done = pending.pop()
    done(work())
    assert not page.busy
    assert "Conflit sur agenda.txt réglé." in labels(page)


def test_a_refusal_is_reported(
    qapp: QApplication, lab: Session, tmp_path: Path, conflict: FakeProbe
) -> None:
    page = page_for(lab, tmp_path, conflict, Answers())
    (tmp_path / "Work" / "agenda.txt").write_text(
        "changed again", encoding="utf-8"
    )  # after the conflict was found
    button(page, "Garder la version de la clé").click()
    assert any(t.startswith("Rien n'a été fait :") for t in labels(page))
    assert (tmp_path / "Work" / "agenda.txt").read_text(encoding="utf-8") == "changed again"


def test_nothing_to_decide(qapp: QApplication, lab: Session, tmp_path: Path) -> None:
    page = page_for(lab, tmp_path, FakeProbe(), Answers())
    assert "Aucun conflit." in labels(page)
    assert "Aucun miroir ni dossier dans les deux sens." in labels(page)


def test_the_home_page_is_told_what_waits(
    qapp: QApplication, lab: Session, tmp_path: Path, mirror: FakeProbe
) -> None:
    """09 g: the Accueil's waiting block follows what Décisions finds and applies."""
    told: list[tuple[str, int]] = []
    page = page_for(lab, tmp_path, mirror, Answers(), told=told)
    button(page, "Chercher les suppressions").click()
    assert told == [("Photos mirror", 2)]
    {b.text().split()[0]: b for b in page.findChildren(QCheckBox)}["b.jpg"].setChecked(False)
    button(page, "Envoyer à la corbeille").click()
    assert told[-1] == ("Photos mirror", 1)
