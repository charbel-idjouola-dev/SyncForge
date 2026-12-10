"""The windows « Voir avant » and « Exclusions » of the Accueil (milestone 09 i)."""

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QLabel
from tests.desktop.test_assistant import Later
from tests.desktop.test_home_actions import make_home
from tests.integration.lab_world import FakeProbe, Session, drive

from syncforge.application.first_run import Progress, StopRequest
from syncforge.application.protections import RunPlan
from syncforge.domain.enums import SetPolicy
from syncforge.infrastructure.first_run import Choice, FirstRun
from syncforge.infrastructure.overview import load_overview
from syncforge.infrastructure.protections import Protections
from syncforge.interfaces.desktop import texts
from syncforge.interfaces.desktop.folder_dialogs import PlanDialog, RulesDialog
from syncforge.interfaces.desktop.home import HomePage

pytestmark = pytest.mark.desktop


def lines_of(dialog: PlanDialog) -> list[str]:
    return [line.text() for line in dialog.lines]


def test_see_before_then_close_changes_nothing(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    home, docs, root = make_home(qapp, lab, tmp_path)
    (docs / "nouveau.txt").write_text("neuf", encoding="utf-8")
    home.plan_buttons["Documents"].click()
    dialog = home.plan_dialog
    assert dialog is not None and dialog.isVisible()
    shown = lines_of(dialog)
    assert shown[0] == "Nouveaux, copiés vers la clé : 1 (nouveau.txt)"
    assert shown[-1] == "Rien n'a encore été écrit."
    assert dialog.close_button.isDefault() and dialog.launch_button.isEnabled()
    dialog.close_button.click()
    assert not (root / "SyncForge Backups" / "Documents" / "nouveau.txt").exists()


def test_see_before_then_launch(qapp: QApplication, lab: Session, tmp_path: Path) -> None:
    home, docs, root = make_home(qapp, lab, tmp_path)
    (docs / "nouveau.txt").write_text("neuf", encoding="utf-8")
    home.plan_buttons["Documents"].click()
    assert home.plan_dialog is not None
    home.plan_dialog.launch_button.click()
    assert (root / "SyncForge Backups" / "Documents" / "nouveau.txt").is_file()
    assert "« Documents » : c'est à jour. 1 fichier copié" in home.result_text.text()


def test_the_plan_is_computed_in_the_background(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    later = Later()
    home, _, _ = make_home(qapp, lab, tmp_path, run=later)
    home.plan_buttons["Travail mirror"].click()
    assert home.previewing == "Travail mirror"
    assert "Calcul de ce qui va changer pour « Travail mirror »" in home.run_text.text()
    assert not home.run_all_button.isEnabled()
    assert not any(b.isEnabled() for b in home.rules_buttons.values())
    later.finish()
    assert home.previewing is None and home.plan_dialog is not None
    assert "Rien de nouveau à copier." in lines_of(home.plan_dialog)
    assert home.run_all_button.isEnabled()


def test_without_the_drive_see_before_is_greyed(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    home, _, _ = make_home(qapp, lab, tmp_path, plugged=False)
    assert not any(b.isEnabled() for b in home.plan_buttons.values())
    assert all(b.isEnabled() for b in home.rules_buttons.values())


def test_launch_is_refused_without_enough_space(qapp: QApplication) -> None:
    plan = RunPlan(
        name="Documents",
        policy=SetPolicy.VERSIONED,
        new=("gros.iso",),
        modified=(),
        moved=(),
        deleted=(),
        unchanged=0,
        bytes_to_copy=10**9,
        free_bytes=10**6,
    )
    launched: list[str] = []
    dialog = PlanDialog(plan, launched.append)
    assert not dialog.launch_button.isEnabled()
    assert any("ce n'est PAS assez" in line for line in lines_of(dialog))
    dialog.launch_button.click()
    assert launched == []


def test_plan_wording_for_a_mirror_and_a_backup() -> None:
    def plan(policy: SetPolicy) -> RunPlan:
        return RunPlan(
            "X", policy, (), (), (), ("a.txt",), unchanged=2, bytes_to_copy=0, free_bytes=10**9
        )

    assert "à décider dans la page Décisions" in texts.plan_text(plan(SetPolicy.MIRROR))[0]
    assert "leurs copies restent sur la clé" in texts.plan_text(plan(SetPolicy.VERSIONED))[0]


def test_the_rules_window(qapp: QApplication, lab: Session, tmp_path: Path) -> None:
    home, docs, root = make_home(qapp, lab, tmp_path)
    (docs / "Brouillons").mkdir()
    (docs / "Brouillons" / "b.txt").write_text("b", encoding="utf-8")
    (docs / "x.tmp").write_text("t", encoding="utf-8")
    home.rules_buttons["Documents"].click()
    dialog = home.rules_dialog
    assert dialog is not None and dialog.rules() == []
    assert not dialog.remove_button.isEnabled()

    dialog.field.setText("../ailleurs")
    dialog.add_button.click()
    assert dialog.rules() == [] and dialog.message.objectName() == "warning"
    assert dialog.field.text() == "../ailleurs"  # kept, to correct it

    dialog.suggestion_buttons["Fichiers temporaires"].click()
    assert dialog.rules() == ["*.tmp", "*.temp"] and dialog.message.objectName() == "good"

    chosen: list[Path] = [docs / "Brouillons", docs, tmp_path]
    service = Protections(tmp_path / "lab.sqlite3", FakeProbe(), pc_store=tmp_path / "s")
    picker = RulesDialog(service, "Documents", docs, chooser=lambda _: chosen.pop(0))
    picker.folder_button.click()
    assert picker.rules()[-1] == "Brouillons"
    picker.folder_button.click()
    assert "dossier protégé lui-même" in picker.message.text()
    picker.folder_button.click()
    assert "sous-dossier du dossier protégé" in picker.message.text()

    dialog.refresh()
    dialog.rule_list.setCurrentRow(0)
    dialog.remove_button.click()
    assert dialog.rules() == ["*.temp", "Brouillons"]
    dialog.accept()

    home.run_buttons["Documents"].click()
    copy = root / "SyncForge Backups" / "Documents"
    assert (copy / "x.tmp").is_file()  # *.tmp was removed again
    assert not (copy / "Brouillons").exists()


def test_a_two_way_card_says_exclusions_are_not_offered_yet(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    docs = tmp_path / "Travail"
    docs.mkdir()
    (docs / "a.txt").write_text("a", encoding="utf-8")
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    FirstRun(tmp_path / "lab.sqlite3", probe, pc_store=tmp_path / "s").start(
        Choice(docs, key.mount_point, SetPolicy.TWO_WAY), Progress(), StopRequest()
    )
    home = HomePage(
        lambda: load_overview(lab.catalog, probe, lab.now),
        lambda: lab.now,
        protections=Protections(tmp_path / "lab.sqlite3", probe, pc_store=tmp_path / "s"),
    )
    home.refresh()
    assert home.rules_buttons == {} and "Travail sync" in home.plan_buttons
    assert texts.TWO_WAY_RULES in [w.text() for w in home.findChildren(QLabel)]
