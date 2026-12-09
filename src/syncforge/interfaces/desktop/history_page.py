"""Historique page: everything SyncForge did, most recent first (D09.6).

The owner's choices (2026-12-09): the last 30 days at the opening; runs in a row
that changed nothing are one line. Read only: the page changes no file; it can
save a report (text or JSON) where the person chooses.
"""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QListWidget,
    QPushButton,
    QScrollArea,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from syncforge.application.errors import SyncForgeError
from syncforge.application.history import (
    DEFAULT_PERIOD,
    Details,
    EventKind,
    HistoryEvent,
    HistoryLine,
    Period,
    QuietRuns,
    group_quiet,
    select,
    start_of,
    subjects,
    technical_report,
)
from syncforge.infrastructure.history import History
from syncforge.interfaces.desktop import texts
from syncforge.interfaces.desktop.widgets import card, label

type Saver = Callable[[Path], Path | None]
LINE_ROLE = Qt.ItemDataRole.UserRole
PERIODS = (Period.WEEK, Period.MONTH, Period.YEAR, Period.ALL)
KINDS = tuple(EventKind)
ALL_SUBJECTS = "Tous les dossiers et clés"
COLUMN_WIDTHS = (225, 270, 160)
"""Quand, Action, Résultat; what was done takes the rest."""
COLUMNS = len(COLUMN_WIDTHS) + 1


def choose_report_file(suggested: Path) -> Path | None:
    chosen, _ = QFileDialog.getSaveFileName(
        None,
        "Enregistrer le rapport",
        str(suggested),
        "Texte lisible (*.txt);;Rapport technique JSON (*.json)",
    )
    return Path(chosen) if chosen else None


def _button(text: str, name: str = "secondary") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    return button


class HistoryPage(QScrollArea):
    def __init__(
        self,
        service: History,
        clock: Callable[[], datetime],
        *,
        saver: Saver = choose_report_file,
        go_restore: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self._service = service
        self._clock = clock
        self._save_as = saver
        self._events: list[HistoryEvent] = []
        self._lines: list[HistoryLine] = []
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        self.setWidget(body)
        outer = QVBoxLayout(body)
        outer.setContentsMargins(36, 28, 36, 28)
        outer.setSpacing(16)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.addWidget(label("Historique", "title"))
        titles.addWidget(
            label("Tout ce que SyncForge a fait, du plus récent au plus ancien.", "muted")
        )
        header.addLayout(titles, 1)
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

        # Filters
        self.period_box = QComboBox()
        for period in PERIODS:
            self.period_box.addItem(texts.PERIOD[period])
        self.period_box.setCurrentIndex(PERIODS.index(DEFAULT_PERIOD))
        self.period_box.currentIndexChanged.connect(self.refresh)
        self.kind_box = QComboBox()
        self.kind_box.addItem("Toutes les actions")
        for kind in KINDS:
            self.kind_box.addItem(texts.KIND_FILTER[kind])
        self.kind_box.currentIndexChanged.connect(self._show)
        self.subject_box = QComboBox()
        self.subject_box.addItem(ALL_SUBJECTS)
        self.subject_box.currentIndexChanged.connect(self._show)
        self.problems_only = QCheckBox("Seulement les problèmes")
        self.problems_only.toggled.connect(self._show)
        filters = QHBoxLayout()
        filters.setSpacing(10)
        for widget in (self.period_box, self.kind_box, self.subject_box):
            filters.addWidget(widget)
        filters.addWidget(self.problems_only)
        filters.addStretch(1)

        self.found = label("", "muted")
        self.empty_note = label("Rien dans cette période.", "muted")
        self.tree = QTreeWidget()
        self.tree.setColumnCount(COLUMNS)
        self.tree.setHeaderLabels(["Quand", "Action", "Résultat", "Ce qui a été fait"])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setMinimumHeight(320)
        self.tree.setAlternatingRowColors(False)
        header_view = self.tree.header()
        for column, width in enumerate(COLUMN_WIDTHS):
            header_view.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
            self.tree.setColumnWidth(column, width)
        header_view.setSectionResizeMode(COLUMNS - 1, QHeaderView.ResizeMode.Stretch)
        self.tree.currentItemChanged.connect(self._selected)
        outer.addWidget(card(filters, self.found, self.tree, self.empty_note))

        # Details of the selected line
        self.detail_title = label("Détail", "section")
        self.detail_text = label("Choisissez une ligne pour voir son détail.", "muted", wrap=True)
        self.files = QListWidget()
        self.files.setMinimumHeight(160)
        self.files.hide()
        self.more_note = label("", "muted", wrap=True)
        self.more_note.hide()
        restore_row = QHBoxLayout()
        restore_row.addWidget(
            label("Pour retrouver une ancienne version d'un fichier : page Restaurer.", "muted"),
            1,
        )
        self.restore_button = _button("Aller à Restaurer")
        if go_restore is not None:
            self.restore_button.clicked.connect(go_restore)
        else:
            self.restore_button.hide()
        restore_row.addWidget(self.restore_button)
        outer.addWidget(
            card(self.detail_title, self.detail_text, self.files, self.more_note, restore_row)
        )
        outer.addStretch(1)

    # ----- Reading ------------------------------------------------------------------

    @property
    def period(self) -> Period:
        return PERIODS[max(self.period_box.currentIndex(), 0)]

    def refresh(self, _: object = None) -> None:
        try:
            self._events = self._service.events(start_of(self.period, self._clock()))
        except SyncForgeError as error:
            self._say(f"Lecture impossible : {error.message}")
            self._events = []
        else:
            self.status.hide()
        keep = self.subject_box.currentText()
        names = subjects(self._events)
        self.subject_box.blockSignals(True)
        self.subject_box.clear()
        self.subject_box.addItem(ALL_SUBJECTS)
        self.subject_box.addItems(names)
        self.subject_box.setCurrentIndex(names.index(keep) + 1 if keep in names else 0)
        self.subject_box.blockSignals(False)
        self._show()

    def _filters(self) -> tuple[EventKind | None, str | None, bool]:
        kind_index = self.kind_box.currentIndex()
        kind = KINDS[kind_index - 1] if kind_index > 0 else None
        subject = self.subject_box.currentText() if self.subject_box.currentIndex() > 0 else None
        return kind, subject, self.problems_only.isChecked()

    def _show(self, _: object = None) -> None:
        kind, subject, problems = self._filters()
        events = select(self._events, kind=kind, subject=subject, problems_only=problems)
        self._lines = group_quiet(events)
        now = self._clock()
        self.tree.clear()
        bold = QFont()
        bold.setBold(True)
        for index, line in enumerate(self._lines):
            if isinstance(line, QuietRuns):
                when, action, names, summary = texts.quiet_runs(line, now)
                item = QTreeWidgetItem([when, f"{action} ({names})", "Réussi", summary])
            else:
                item = QTreeWidgetItem(
                    [
                        texts.moment(line.at, now),
                        texts.event_title(line),
                        texts.OUTCOME[line.outcome],
                        texts.event_summary(line),
                    ]
                )
                if line.has_problems:
                    for column in range(COLUMNS):
                        item.setFont(column, bold)
            for column in range(COLUMNS):
                item.setToolTip(column, item.text(column))
            item.setData(0, LINE_ROLE, index)
            self.tree.addTopLevelItem(item)
        self.found.setText(texts.plural(len(events), "événement"))
        self.empty_note.setVisible(not self._lines)
        self.tree.setVisible(bool(self._lines))
        self.export_button.setEnabled(bool(self._lines))
        self._clear_details()

    # ----- Details ------------------------------------------------------------------

    def _clear_details(self) -> None:
        self.detail_title.setText("Détail")
        self.detail_text.setText("Choisissez une ligne pour voir son détail.")
        self.files.clear()
        self.files.hide()
        self.more_note.hide()

    def _line_of(self, item: QTreeWidgetItem | None) -> HistoryLine | None:
        if item is None:
            return None
        index = item.data(0, LINE_ROLE)
        return self._lines[index] if isinstance(index, int) and index < len(self._lines) else None

    def _selected(self, item: QTreeWidgetItem | None, _: QTreeWidgetItem | None = None) -> None:
        line = self._line_of(item)
        if line is None:
            self._clear_details()
            return
        now = self._clock()
        self.files.clear()
        self.more_note.hide()
        if isinstance(line, QuietRuns):
            when, action, names, summary = texts.quiet_runs(line, now)
            self.detail_title.setText(action)
            self.detail_text.setText(f"{names} : {summary}, {when}.")
            for event in line.events:
                self.files.addItem(
                    f"{texts.moment(event.at, now)} — {texts.EVENT_KIND[event.kind]}"
                    f" « {event.subject} » : {texts.event_summary(event)}"
                )
            self.files.show()
            return
        self.detail_title.setText(f"{texts.event_title(line)}, {texts.moment(line.at, now)}")
        self.detail_text.setText(f"{texts.OUTCOME[line.outcome]} : {texts.event_summary(line)}")
        try:
            details = self._service.details(line.ref)
        except SyncForgeError as error:
            self._say(f"Lecture impossible : {error.message}")
            return
        for detail in details.lines:
            self.files.addItem(texts.detail_line(detail))
        self.files.setVisible(bool(details.lines))
        notes: list[str] = []
        if details.total > len(details.lines):
            notes.append(
                f"… et {texts.number(details.total - len(details.lines))} autres :"
                " le rapport exporté les donne tous pour les lignes avec des problèmes."
            )
        if details.hidden_unchanged:
            unchanged = texts.plural(
                details.hidden_unchanged, "fichier inchangé", "fichiers inchangés"
            )
            notes.append(f"{unchanged} (non listés).")
        self.more_note.setText(" ".join(notes))
        self.more_note.setVisible(bool(notes))

    # ----- Report ---------------------------------------------------------------------

    def _export(self) -> None:
        now = self._clock()
        suggested = (
            Path.home() / "Documents" / f"SyncForge historique {now.astimezone():%Y-%m-%d}.txt"
        )
        destination = self._save_as(suggested)
        if destination is None:
            return
        events = [line for line in self._lines if isinstance(line, HistoryEvent)]
        try:
            details: dict[str, Details] = {
                e.ref: self._service.details(e.ref) for e in events if e.has_problems
            }
            if destination.suffix.lower() == ".json":
                shown = [e for line in self._lines for e in self._events_of(line)]
                text = technical_report(shown, details, made_at=now)
            else:
                text = texts.history_report(
                    self._lines, details, now=now, filters=self._filters_text()
                )
            saved = self._service.save_report(destination, text)
        except (SyncForgeError, OSError) as error:
            message = error.message if isinstance(error, SyncForgeError) else str(error)
            self._say(f"Le rapport n'a pas pu être enregistré : {message}")
            return
        self._say(f"Rapport enregistré : {saved}")

    @staticmethod
    def _events_of(line: HistoryLine) -> tuple[HistoryEvent, ...]:
        return line.events if isinstance(line, QuietRuns) else (line,)

    def _filters_text(self) -> str:
        parts = [
            texts.PERIOD[self.period],
            self.kind_box.currentText(),
            self.subject_box.currentText(),
        ]
        if self.problems_only.isChecked():
            parts.append("seulement les problèmes")
        return ", ".join(parts)

    def _say(self, text: str) -> None:
        self.status.setText(text)
        self.status.show()
