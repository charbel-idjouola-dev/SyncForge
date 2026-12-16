"""Rapports page: a summary of a period and the person's decisions (UI-25, UI-26;
D09.6, D09-j).

Read only: the page changes no file and no drive; it can save the report (text or
JSON) where the person chooses. The technical journal stays in Historique; here the
person's own decisions are listed apart.
"""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from syncforge.application.errors import SyncForgeError
from syncforge.application.history import DEFAULT_PERIOD, Period
from syncforge.application.reports import PeriodReport, technical
from syncforge.infrastructure.reports import Reports
from syncforge.interfaces.desktop import texts
from syncforge.interfaces.desktop.history_page import Saver, choose_report_file
from syncforge.interfaces.desktop.widgets import card, label

PERIODS = (Period.WEEK, Period.MONTH, Period.YEAR, Period.ALL)


def _button(text: str, name: str = "secondary") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    return button


SHOWN_ROWS = 8
"""Lines shown before the list scrolls."""


def _list() -> QListWidget:
    widget = QListWidget()
    widget.setWordWrap(True)
    widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    return widget


class ReportsPage(QScrollArea):
    def __init__(
        self,
        service: Reports,
        clock: Callable[[], datetime],
        *,
        saver: Saver = choose_report_file,
        go_history: Callable[[], object] | None = None,
    ) -> None:
        super().__init__()
        self._service = service
        self._clock = clock
        self._save_as = saver
        self.report: PeriodReport | None = None
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        self.setWidget(body)
        outer = QVBoxLayout(body)
        outer.setContentsMargins(36, 28, 36, 28)
        outer.setSpacing(16)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.addWidget(label("Rapports", "title"))
        titles.addWidget(
            label("Le bilan d'une période, et les décisions que vous avez prises.", "muted")
        )
        header.addLayout(titles, 1)
        self.period_box = QComboBox()
        for period in PERIODS:
            self.period_box.addItem(texts.PERIOD[period])
        self.period_box.setCurrentIndex(PERIODS.index(DEFAULT_PERIOD))
        self.period_box.currentIndexChanged.connect(self.refresh)
        header.addWidget(self.period_box, 0, Qt.AlignmentFlag.AlignBottom)
        self.export_button = _button("Exporter le rapport…")
        self.export_button.clicked.connect(self._export)
        header.addWidget(self.export_button, 0, Qt.AlignmentFlag.AlignBottom)
        self.refresh_button = _button("Actualiser")
        self.refresh_button.clicked.connect(self.refresh)
        header.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignBottom)
        outer.addLayout(header)
        self.status = label("", "muted", wrap=True)
        self.status.hide()
        outer.addWidget(self.status)

        self.protection = label("", wrap=True)
        self.excluded = label("", "muted", wrap=True)
        outer.addWidget(
            card(label("Protection aujourd'hui", "section"), self.protection, self.excluded)
        )
        self.copies = _list()
        self.drives = _list()
        self.others = label("", wrap=True)
        outer.addWidget(card(label("Copies", "section"), self.copies))
        outer.addWidget(card(label("Clés", "section"), self.drives, self.others))
        self.problems = _list()
        history_row = QHBoxLayout()
        history_row.addWidget(
            label("Le détail de chaque passage est dans l'Historique.", "muted"), 1
        )
        self.history_button = _button("Aller à l'Historique")
        if go_history is not None:
            self.history_button.clicked.connect(go_history)
        else:
            self.history_button.hide()
        history_row.addWidget(self.history_button)
        outer.addWidget(card(label("Ce qui n'a pas marché", "section"), self.problems, history_row))
        self.decisions = _list()
        outer.addWidget(
            card(
                label("Vos décisions", "section"),
                label(
                    "Ce que vous avez décidé vous-même, à part du journal technique."
                    " Les réglages modifiés avant la version 0.25 n'y figurent pas.",
                    "muted",
                    wrap=True,
                ),
                self.decisions,
            )
        )
        outer.addStretch(1)

    @property
    def period(self) -> Period:
        return PERIODS[max(self.period_box.currentIndex(), 0)]

    def refresh(self, _: object = None) -> None:
        try:
            report = self._service.summary(self.period)
        except SyncForgeError as error:
            self._say(f"Lecture impossible : {error.message}")
            return
        self.status.hide()
        self.report = report
        now = self._clock()
        self.protection.setText(
            f"{texts.plural(report.all_files, 'fichier suivi', 'fichiers suivis')} — "
            + texts.protection_line(report)
        )
        self.excluded.setText(
            f"{texts.plural(report.excluded, 'fichier exclu', 'fichiers exclus')} par vos règles."
            if report.excluded
            else ""
        )
        self.excluded.setVisible(bool(report.excluded))
        self._fill(self.copies, [texts.folder_activity(a) for a in report.folders], "Aucune copie.")
        self._fill(self.drives, [texts.drive_activity(d) for d in report.drives], "Aucune clé.")
        self.others.setText(
            f"Restaurations : {texts.number(report.restores)}"
            f" ({texts.plural(report.restored, 'fichier restauré', 'fichiers restaurés')})"
            f" · Conflits tranchés : {texts.number(report.conflicts_decided)}"
        )
        self._fill(
            self.problems,
            [
                f"{texts.moment(e.at, now)} — {texts.event_title(e)} : {texts.event_summary(e)}"
                + (f" ({e.note})" if e.note else "")
                for e in report.problems
            ],
            "Rien : tout a marché sur la période.",
        )
        self._fill(
            self.decisions,
            [
                f"{texts.moment(d.at, now)} — {texts.decision_text(d, now)}"
                for d in report.decisions
            ],
            "Aucune décision sur la période.",
        )

    @staticmethod
    def _fill(widget: QListWidget, lines: list[str], empty: str) -> None:
        widget.clear()
        for line in lines:
            widget.addItem(line)
        if not lines:
            item = QListWidgetItem(empty)
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            widget.addItem(item)
        rows = min(widget.count(), SHOWN_ROWS)
        row = max(widget.sizeHintForRow(0), 22)
        widget.setFixedHeight(rows * (row + 4) + 2 * widget.frameWidth() + 8)

    def _export(self) -> None:
        if self.report is None:
            self.refresh()
        report = self.report
        if report is None:
            return
        now = self._clock()
        suggested = Path.home() / "Documents" / f"SyncForge bilan {now.astimezone():%Y-%m-%d}.txt"
        destination = self._save_as(suggested)
        if destination is None:
            return
        text = (
            technical(report)
            if destination.suffix.lower() == ".json"
            else texts.period_report(report, now)
        )
        try:
            saved = self._service.save(destination, text)
        except SyncForgeError as error:
            self._say(f"Le rapport n'a pas pu être enregistré : {error.message}")
            return
        self._say(f"Rapport enregistré : {saved}")

    def _say(self, text: str) -> None:
        self.status.setText(text)
        self.status.show()
