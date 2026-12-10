"""Home page: the state of protection at a glance (UI-07, D09.2).

It reads only; its one acting button opens the first-run assistant (09 f).
"""

from collections.abc import Callable
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from syncforge.application.overview import DriveStatus, FolderFacts, Overview, Protection
from syncforge.domain.enums import SpaceLevel
from syncforge.interfaces.desktop import texts
from syncforge.interfaces.desktop.widgets import card, clear, label

COLUMNS = 3


class HomePage(QScrollArea):
    def __init__(
        self,
        load: Callable[[], Overview],
        clock: Callable[[], datetime],
        parent: QWidget | None = None,
        *,
        on_protect: Callable[[], object] | None = None,
    ) -> None:
        super().__init__(parent)
        self._load = load
        self._clock = clock
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        self.setWidget(body)
        outer = QVBoxLayout(body)
        outer.setContentsMargins(36, 28, 36, 28)
        outer.setSpacing(18)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.addWidget(label("Accueil", "title"))
        self.next_run = label("", "muted", wrap=True)
        titles.addWidget(self.next_run)
        header.addLayout(titles, 1)
        self.protect_button = QPushButton("Protéger un dossier")
        self.protect_button.setObjectName("primary")
        self.protect_button.setToolTip("Ouvrir l'assistant : un dossier, une clé, une protection")
        if on_protect is not None:
            self.protect_button.clicked.connect(on_protect)
        else:
            self.protect_button.hide()
        header.addWidget(self.protect_button, 0, Qt.AlignmentFlag.AlignBottom)
        self.refresh_button = QPushButton("Actualiser")
        self.refresh_button.setObjectName("secondary")
        self.refresh_button.setToolTip("Relire le catalogue et les supports branchés")
        self.refresh_button.clicked.connect(self.refresh)
        header.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignBottom)
        outer.addLayout(header)

        self.headline = label("", "headline")
        self.headline_detail = label("", "muted", wrap=True)
        outer.addWidget(card(self.headline, self.headline_detail))

        outer.addWidget(label("Dossiers suivis", "section"))
        self.folders = QGridLayout()
        self.folders.setSpacing(14)
        outer.addLayout(self.folders)

        lower = QHBoxLayout()
        lower.setSpacing(14)
        self.drives = QVBoxLayout()
        self.drives.setSpacing(12)
        self.attention = QVBoxLayout()
        self.attention.setSpacing(8)
        lower.addWidget(card(label("Supports", "section"), self.drives), 1)
        lower.addWidget(card(label("En attente de votre décision", "section"), self.attention), 1)
        outer.addLayout(lower)
        outer.addStretch(1)
        self.overview: Overview | None = None

    def refresh(self) -> None:
        overview = self._load()
        now = self._clock()
        self.overview = overview
        if overview.next_automatic_run is None:
            self.next_run.setText("Aucune tâche automatique")
        elif overview.next_automatic_run <= now:
            self.next_run.setText("Une tâche automatique est due : elle passe au prochain passage")
        else:
            when = texts.moment(overview.next_automatic_run, now)
            self.next_run.setText(f"Prochaine tâche automatique {when}")

        self.headline.setText(texts.HEADLINE[overview.protection])
        self.headline.setObjectName(
            "good" if overview.protection is Protection.PROTECTED else "warning"
        )
        self.headline.setStyleSheet("font-size: 13pt;")
        drive_count = len(overview.drives)
        detail = (
            f"{texts.plural(len(overview.folders), 'dossier suivi', 'dossiers suivis')}"
            f" sur {texts.plural(drive_count, 'support')}"
        )
        if overview.attention:
            detail += f" · {texts.plural(len(overview.attention), 'point')} à voir"
        if overview.protection is Protection.NOTHING:
            detail = "Aucun dossier n'est encore suivi par SyncForge."
        self.headline_detail.setText(detail)

        clear(self.folders)
        for index, folder in enumerate(overview.folders):
            self.folders.addWidget(self._folder(folder, now), index // COLUMNS, index % COLUMNS)
        if not overview.folders:
            self.folders.addWidget(label("Aucun dossier suivi pour l'instant.", "muted"), 0, 0)
        for column in range(COLUMNS):
            self.folders.setColumnStretch(column, 1)

        clear(self.drives)
        for drive in overview.drives:
            self.drives.addLayout(self._drive(drive, now))
        if not overview.drives:
            self.drives.addWidget(label("Aucun support préparé.", "muted"))
        self.drives.addStretch(1)

        clear(self.attention)
        for item in overview.attention:
            self.attention.addWidget(
                card(label(texts.attention(item), wrap=True), name="attention")
            )
        if not overview.attention:
            self.attention.addWidget(label("Rien à décider pour l'instant.", "muted"))
        self.attention.addStretch(1)
        self.style().unpolish(self.headline)
        self.style().polish(self.headline)

    def _folder(self, folder: FolderFacts, now: datetime) -> QWidget:
        top = QHBoxLayout()
        top.addWidget(label(folder.name, "section", wrap=True), 1)
        top.addWidget(label(texts.POLICY[folder.policy], "badge"))
        lines: list[QWidget] = [
            label(f"{folder.source}  →  « {folder.drive_label} »", "muted", wrap=True)
        ]
        state = texts.folder_state(folder, now)
        failed = folder.last_run_failed
        lines.append(
            label(state, "warning" if folder.last_done_at is None or failed else "good", wrap=True)
        )
        if failed:
            lines.append(
                label("Le dernier passage ne s'est pas bien terminé", "warning", wrap=True)
            )
        if folder.open_conflicts:
            conflicts = texts.plural(folder.open_conflicts, "conflit")
            lines.append(label(f"{conflicts} à trancher", "warning"))
        automatic = (
            "Manuel"
            if folder.automatic_every is None
            else f"Automatique, {texts.period(folder.automatic_every)}"
        )
        lines.append(label(automatic, "muted", wrap=True))
        return card(top, *lines)

    def _drive(self, status: DriveStatus, now: datetime) -> QVBoxLayout:
        facts = status.facts
        block = QVBoxLayout()
        block.setSpacing(4)
        top = QHBoxLayout()
        where = texts.connection_place(facts.mount_point, recognised=facts.recognised)
        top.addWidget(label(f"« {facts.label} » · {where}", "section", wrap=True), 1)
        if status.used_ratio is not None:
            top.addWidget(label(f"{round(status.used_ratio * 100)} % utilisé", "muted"))
        block.addLayout(top)
        if status.used_ratio is not None:
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setValue(round(status.used_ratio * 1000))
            bar.setTextVisible(False)
            bar.setAccessibleName(f"Espace utilisé : {round(status.used_ratio * 100)} %")
            bar.setProperty("level", "normal" if status.space is None else status.space.value)
            block.addWidget(bar)
        notes: list[str] = []
        if facts.capacity_bytes and facts.free_bytes is not None:
            notes.append(
                f"{texts.size(facts.free_bytes)} libres sur {texts.size(facts.capacity_bytes)}"
            )
        if status.space not in (None, SpaceLevel.NORMAL):
            notes.append(texts.SPACE[status.space])
        if facts.last_verified_at is None:
            notes.append("jamais vérifié")
        else:
            notes.append(f"vérifié {texts.moment(facts.last_verified_at, now)}")
        block.addWidget(label(" · ".join(notes), "muted", wrap=True))
        if facts.damaged_copies:
            damaged = texts.plural(
                facts.damaged_copies, "copie abîmée ou manquante", "copies abîmées ou manquantes"
            )
            block.addWidget(label(damaged, "warning"))
        return block
