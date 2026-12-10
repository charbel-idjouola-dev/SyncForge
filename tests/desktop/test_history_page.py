"""The Historique page: what SyncForge did, filters, details and the report."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from syncforge.application.history import (
    DetailLine,
    Details,
    EventKind,
    HistoryEvent,
    Outcome,
)
from syncforge.infrastructure.history import History
from syncforge.interfaces.desktop.history_page import HistoryPage

pytestmark = pytest.mark.desktop

NOW = datetime(2026, 12, 9, 12, tzinfo=UTC)
QUIET = (("unchanged", 4),)


def event(
    ref: str,
    hours: float,
    kind: EventKind = EventKind.BACKUP,
    *,
    subject: str = "Documents",
    outcome: Outcome = Outcome.DONE,
    counts: tuple[tuple[str, int], ...] = (("copied", 2), ("unchanged", 3)),
) -> HistoryEvent:
    return HistoryEvent(ref, NOW - timedelta(hours=hours), kind, subject, outcome, counts)


EVENTS = [
    event("op:new", 1),
    event("op:q1", 2, counts=QUIET),
    event("op:q2", 3, counts=QUIET),
    event("op:q3", 4, counts=QUIET, subject="Photos"),
    event(
        "sync:s", 5, EventKind.SYNC, subject="Travail sync", counts=(("to_key", 1), ("waiting", 1))
    ),
    event("op:bad", 6, outcome=Outcome.PROBLEMS, counts=(("copied", 1), ("error", 1))),
    event("op:old", 24 * 40),
]


class FakeHistory(History):
    def __init__(self) -> None:
        super().__init__(Path("unused"))
        self.since: list[datetime | None] = []
        self.saved: list[tuple[Path, str]] = []

    def events(self, since: datetime | None = None) -> list[HistoryEvent]:
        self.since.append(since)
        return [e for e in EVENTS if since is None or e.at >= since]

    def details(self, ref: str) -> Details:
        if ref == "op:bad":
            return Details((DetailLine("a.txt", "error", True, "Access denied"),), 1)
        if ref == "op:new":
            lines = tuple(DetailLine(f"f{i}.txt", "copied") for i in range(2))
            return Details(lines, 600, 3)
        return Details()

    def save_report(self, destination: Path, text: str) -> Path:
        self.saved.append((destination, text))
        return destination


def page(saver: list[Path | None] | None = None) -> tuple[HistoryPage, FakeHistory]:
    service = FakeHistory()
    answers = saver if saver is not None else [None]
    shown = HistoryPage(service, lambda: NOW, saver=lambda _: answers[0])
    shown.refresh()
    return shown, service


def rows(shown: HistoryPage) -> list[list[str]]:
    tree = shown.tree
    return [
        [item.text(c) for c in range(4)]
        for item in (tree.topLevelItem(i) for i in range(tree.topLevelItemCount()))
        if item is not None
    ]


def pick(shown: HistoryPage, row: int) -> None:
    item = shown.tree.topLevelItem(row)
    assert item is not None
    shown.tree.setCurrentItem(item)


def test_opens_on_the_last_30_days(qapp: QApplication) -> None:
    shown, service = page()
    assert service.since == [NOW - timedelta(days=30)]
    assert shown.period_box.currentText() == "30 derniers jours"
    assert shown.found.text() == "6 événements"
    shown.period_box.setCurrentIndex(3)  # Depuis le début
    assert service.since[-1] is None
    assert shown.found.text() == "7 événements"


def test_runs_that_changed_nothing_are_one_line(qapp: QApplication) -> None:
    shown, _ = page()
    table = rows(shown)
    assert len(table) == 4
    assert table[0][1] == "Sauvegarde « Documents »"
    assert table[0][3].startswith("2 fichiers copiés")
    assert table[1][1] == "Passages sans changement (Documents, Photos)"
    assert table[1][3] == "3 passages, rien de changé"
    assert table[2][1] == "Synchronisation « Travail sync »"
    assert "en attente de votre décision" in table[2][3]
    assert table[3][2] == "Avec des problèmes"


def test_filters(qapp: QApplication) -> None:
    shown, _ = page()
    shown.problems_only.setChecked(True)
    assert [r[2] for r in rows(shown)] == ["Avec des problèmes"]
    shown.problems_only.setChecked(False)
    shown.kind_box.setCurrentText("Synchronisations")
    assert [r[1] for r in rows(shown)] == ["Synchronisation « Travail sync »"]
    shown.kind_box.setCurrentIndex(0)
    shown.subject_box.setCurrentText("Photos")
    assert [r[0] for r in rows(shown)] == [
        "aujourd'hui à " + (NOW - timedelta(hours=4)).astimezone().strftime("%H:%M")
    ]
    assert rows(shown)[0][3].startswith("Rien de changé")  # a single quiet run stays a line


def test_nothing_in_the_period(qapp: QApplication) -> None:
    shown, _ = page()
    shown.subject_box.setCurrentText("Photos")
    shown.problems_only.setChecked(True)
    assert shown.tree.isHidden() and not shown.empty_note.isHidden()
    assert not shown.export_button.isEnabled()


def test_details_of_a_line(qapp: QApplication) -> None:
    shown, _ = page()
    pick(shown, 0)
    assert shown.detail_title.text().startswith("Sauvegarde « Documents »")
    assert [shown.files.item(i).text() for i in range(shown.files.count())] == [
        "f0.txt — fichier copié",
        "f1.txt — fichier copié",
    ]
    assert "… et 598 autres" in shown.more_note.text()
    assert "3 fichiers inchangés" in shown.more_note.text()
    pick(shown, 3)
    assert shown.files.item(0).text() == "a.txt — erreur (Access denied)"
    pick(shown, 1)
    assert shown.files.count() == 3  # the grouped runs, one by one


def test_text_report(qapp: QApplication, tmp_path: Path) -> None:
    shown, service = page([tmp_path / "rapport.txt"])
    shown.export_button.click()
    ((where, text),) = service.saved
    assert where == tmp_path / "rapport.txt"
    assert text.startswith("Rapport SyncForge — historique")
    assert "Filtres : 30 derniers jours, Toutes les actions" in text
    assert "Passages sans changement" in text
    assert "    a.txt — erreur (Access denied)" in text  # the files of the problems
    assert "f0.txt" not in text
    assert "Rapport enregistré" in shown.status.text()


def test_json_report(qapp: QApplication, tmp_path: Path) -> None:
    shown, service = page([tmp_path / "rapport.json"])
    shown.export_button.click()
    document = json.loads(service.saved[0][1])
    assert [e["outcome"] for e in document["events"]].count("problems") == 1
    assert len(document["events"]) == 6  # grouped runs are listed one by one
    bad = next(e for e in document["events"] if e["outcome"] == "problems")
    assert bad["files"][0]["path"] == "a.txt"


def test_a_cancelled_export_writes_nothing(qapp: QApplication) -> None:
    shown, service = page([None])
    shown.export_button.click()
    assert service.saved == [] and shown.status.isHidden()


def test_the_page_goes_to_restore(qapp: QApplication) -> None:
    went: list[bool] = []
    shown = HistoryPage(FakeHistory(), lambda: NOW, go_restore=lambda: went.append(True))
    shown.restore_button.click()
    assert went == [True]
    alone = HistoryPage(FakeHistory(), lambda: NOW)
    assert alone.restore_button.isHidden()


def test_kept_copies_are_said_plainly() -> None:
    from syncforge.interfaces.desktop import texts

    quiet = event("op:k", 1, counts=(("kept", 1), ("unchanged", 5)))
    assert texts.event_summary(quiet) == (
        "Rien de changé (1 supprimé de l'ordinateur, copie gardée, 5 inchangés)"
    )
