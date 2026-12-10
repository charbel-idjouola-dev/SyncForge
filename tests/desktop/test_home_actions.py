"""Home page, milestone 09 g: copy now, copy all, stop following, resume."""

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication
from tests.desktop.test_assistant import Answers, Later
from tests.integration.lab_world import FakeProbe, Session, drive

from syncforge.application.first_run import Progress, StopRequest
from syncforge.domain.enums import SetPolicy
from syncforge.infrastructure.first_run import Choice, FirstRun
from syncforge.infrastructure.overview import load_overview
from syncforge.infrastructure.protections import Protections
from syncforge.interfaces.desktop.background import Runner, immediately
from syncforge.interfaces.desktop.home import HomePage

pytestmark = pytest.mark.desktop


def make_home(
    qapp: QApplication,
    lab: Session,
    tmp_path: Path,
    *,
    plugged: bool = True,
    run: Runner = immediately,
    confirm: Answers | None = None,
) -> tuple[HomePage, Path, Path]:
    docs = tmp_path / "Documents"
    work = tmp_path / "Travail"
    for folder in (docs, work):
        folder.mkdir()
        (folder / "lettre.txt").write_text("bonjour", encoding="utf-8")
    key = drive(tmp_path / "D", label="MACLE")
    setup = FirstRun(
        tmp_path / "lab.sqlite3", FakeProbe(key), pc_store=tmp_path / "s", clock=lambda: lab.now
    )
    for folder, policy in ((docs, SetPolicy.VERSIONED), (work, SetPolicy.MIRROR)):
        setup.start(Choice(folder, key.mount_point, policy), Progress(), StopRequest())
    probe = FakeProbe(key) if plugged else FakeProbe()
    service = Protections(
        tmp_path / "lab.sqlite3", probe, pc_store=tmp_path / "s", clock=lambda: lab.now
    )
    home = HomePage(
        lambda: load_overview(lab.catalog, probe, lab.now),
        lambda: lab.now,
        protections=service,
        run=run,
        confirm=confirm or Answers(),
    )
    home.refresh()
    return home, docs, Path(key.mount_point)


def test_copy_now_one_folder(qapp: QApplication, lab: Session, tmp_path: Path) -> None:
    home, docs, root = make_home(qapp, lab, tmp_path)
    assert set(home.run_buttons) == {"Documents", "Travail mirror"}
    assert all(b.isEnabled() for b in home.run_buttons.values())
    (docs / "lettre.txt").write_text("bonjour v2", encoding="utf-8")
    home.run_buttons["Documents"].click()
    copy = root / "SyncForge Backups" / "Documents" / "lettre.txt"
    assert copy.read_text(encoding="utf-8") == "bonjour v2"
    assert "« Documents » : c'est à jour. 1 fichier copié" in home.result_text.text()
    assert home.running is None and home.run_box.isHidden()


def test_copy_all_runs_each_folder_and_shows_progress(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    later = Later()
    home, _, _ = make_home(qapp, lab, tmp_path, run=later)
    home.run_all_button.click()
    assert home.running == "Documents" and not home.run_box.isHidden()
    assert "encore 1 après" in home.run_text.text()
    assert not home.run_all_button.isEnabled() and not home.protect_button.isEnabled()
    assert not any(b.isEnabled() for b in (*home.run_buttons.values(), *home.stop_buttons.values()))
    later.finish()
    assert home.running == "Travail mirror"
    later.finish()
    assert home.running is None and not later.waiting
    lines = home.result_text.text().splitlines()
    assert [line.split(" : ")[0] for line in lines] == ["« Documents »", "« Travail mirror »"]
    assert home.run_all_button.isEnabled()


def test_stop_after_the_file_in_progress_skips_the_folders_waiting(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    later = Later()
    home, docs, _ = make_home(qapp, lab, tmp_path, run=later)
    (docs / "lettre.txt").write_text("bonjour v2", encoding="utf-8")
    home.run_all_button.click()
    home.stop_run_button.click()
    assert "arrêt demandé" in home.run_text.text() and not home.stop_run_button.isEnabled()
    later.finish()
    assert home.running is None and not later.waiting  # the mirror was not started
    assert "copie arrêtée à votre demande" in home.result_text.text()


def test_without_the_drive_nothing_can_be_copied(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    home, _, _ = make_home(qapp, lab, tmp_path, plugged=False)
    assert not home.run_all_button.isEnabled()
    assert not any(b.isEnabled() for b in home.run_buttons.values())
    assert home.run_buttons["Documents"].toolTip() == "Branchez la clé « MACLE »"


def test_stop_following_asks_first_then_resume(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    answers = Answers(yes=False)
    home, _, root = make_home(qapp, lab, tmp_path, confirm=answers)
    home.stop_buttons["Documents"].click()
    assert "Rien n'est effacé" in answers.asked[0] and "« MACLE »" in answers.asked[0]
    assert "Documents" in home.run_buttons  # still followed

    answers.yes = True
    before = sorted(root.rglob("*"))
    home.stop_buttons["Documents"].click()
    assert "Documents" not in home.run_buttons and "Documents" in home.resume_buttons
    assert set(home.run_buttons) == {"Travail mirror"}
    assert "n'est plus suivi" in home.result_text.text()
    assert "1 suivi arrêté" in home.headline_detail.text()
    assert sorted(root.rglob("*")) == before

    home.resume_buttons["Documents"].click()
    assert "Documents" in home.run_buttons and not home.resume_buttons
    assert "de nouveau suivi" in home.result_text.text()
