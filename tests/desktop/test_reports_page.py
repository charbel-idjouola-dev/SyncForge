"""Rapports page, milestone 09 p (UI-25, UI-26; D09.6, D09-j)."""

import json
from datetime import timedelta
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QListWidget
from tests.desktop.test_tray import setup as window_setup
from tests.integration.lab_world import Session
from tests.integration.test_drive_care import World, backup_copy

from syncforge.application.first_run import Progress, StopRequest
from syncforge.infrastructure.reports import Reports
from syncforge.interfaces.desktop.reports_page import ReportsPage

pytestmark = pytest.mark.desktop


def lines(widget: QListWidget) -> list[str]:
    return [widget.item(i).text() for i in range(widget.count())]


def make(world: World, saved_to: Path | None = None) -> ReportsPage:
    page = ReportsPage(
        Reports(world.catalog_path, world.probe, clock=world.clock),
        world.clock,
        saver=lambda _: saved_to,
    )
    page.refresh()
    return page


def test_the_summary_is_shown(qapp: QApplication, lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    lab.now += timedelta(hours=1)
    (world.docs / "nouveau.txt").write_text("neuf", encoding="utf-8")
    world.copy()
    backup_copy(world, "nouveau.txt").write_text("NEUF", encoding="utf-8")
    world.care.verify(world.volume_id, Progress(), StopRequest())
    world.protections.add_rule("Documents", "*.tmp")
    page = make(world)
    assert page.protection.text().startswith("3 fichiers suivis — Plusieurs supports : 0")
    assert "Copie unique : 2" in page.protection.text()
    assert "Copie abîmée : 1" in page.protection.text()
    assert page.excluded.text() == "Exclus par vos règles (non comptés ci-dessus) : 0"
    assert not page.excluded.isHidden()
    assert lines(page.copies) == [
        "Sauvegarde « Documents » : 2 passages, 3 fichiers copiés (19 octets)"
    ]
    (key,) = lines(page.drives)
    assert key.startswith("Clé « KEY » : 1 vérification, 1 copie abîmée ou absente")
    (problem,) = lines(page.problems)
    assert "Vérification" in problem
    (decision,) = lines(page.decisions)
    assert decision.endswith("Règle d'exclusion ajoutée à « Documents » : *.tmp")


def test_the_period_changes_what_is_counted(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    lab.now += timedelta(days=10)
    page = make(world)
    assert lines(page.copies) != ["Aucune copie."]  # 30 days by default
    page.period_box.setCurrentIndex(0)  # 7 days
    assert lines(page.copies) == ["Aucune copie."]
    assert lines(page.problems) == ["Rien : tout a marché sur la période."]
    assert lines(page.decisions) == ["Aucune décision sur la période."]


def test_the_report_is_exported_as_text_or_json(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    world.protections.stop_following("Documents")
    text_file = tmp_path / "bilan.txt"
    page = make(world, text_file)
    page.export_button.click()
    text = text_file.read_text(encoding="utf-8")
    assert text.startswith("Rapport SyncForge — bilan\n")
    assert "Vos décisions :" in text and "« Documents » n'est plus suivi" in text
    assert page.status.text() == f"Rapport enregistré : {text_file}"
    json_file = tmp_path / "bilan.json"
    other = make(world, json_file)
    other.export_button.click()
    data = json.loads(json_file.read_text(encoding="utf-8"))
    assert data["report"] == "SyncForge period summary"
    assert data["decisions"][0]["kind"] == "stopped"


def test_a_cancelled_export_writes_nothing(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    world = World(tmp_path, lab)
    page = make(world, None)
    before = set(tmp_path.rglob("*"))
    page.export_button.click()
    assert set(tmp_path.rglob("*")) == before and page.status.isHidden()


def test_the_window_has_the_page(qapp: QApplication, tmp_path: Path) -> None:
    window, _, _ = window_setup(qapp, tmp_path)
    window.nav["Rapports"].click()
    assert window.stack.currentWidget() is window.reports
    assert lines(window.reports.copies)[0].startswith("Sauvegarde « Documents » : 1 passage")
    window.reports.history_button.click()
    assert window.nav["Historique"].isChecked()
