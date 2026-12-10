"""Home page: the state of protection at a glance (UI-07, D09.2).

It opens the first-run assistant (09 f); each followed folder can be copied now,
stopped or resumed, and every folder whose drive is connected copied at once (09 g).
"""

from collections.abc import Callable
from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from syncforge.application.errors import SyncForgeError
from syncforge.application.first_run import Progress, StopRequest
from syncforge.application.overview import DriveStatus, FolderFacts, Overview, Protection
from syncforge.application.protections import RunOutcome
from syncforge.domain.enums import SpaceLevel
from syncforge.infrastructure.protections import Protections
from syncforge.interfaces.desktop import texts
from syncforge.interfaces.desktop.background import Runner, immediately
from syncforge.interfaces.desktop.decisions_page import ask
from syncforge.interfaces.desktop.widgets import card, clear, label

COLUMNS = 3
POLL_MS = 200


def _small(text: str, name: str = "secondary") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    return button


class HomePage(QScrollArea):
    def __init__(
        self,
        load: Callable[[], Overview],
        clock: Callable[[], datetime],
        parent: QWidget | None = None,
        *,
        on_protect: Callable[[], object] | None = None,
        protections: Protections | None = None,
        run: Runner = immediately,
        confirm: Callable[[str, str], bool] = ask,
    ) -> None:
        super().__init__(parent)
        self._load = load
        self._clock = clock
        self._protections = protections
        self._run = run
        self._confirm = confirm
        self.running: str | None = None
        """The folder being copied now, if any."""
        self._queue: list[str] = []
        self._outcomes: list[str] = []
        self._progress = Progress()
        self._stop = StopRequest()
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._show_progress)
        self.run_buttons: dict[str, QPushButton] = {}
        self.stop_buttons: dict[str, QPushButton] = {}
        self.resume_buttons: dict[str, QPushButton] = {}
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
        self.run_all_button = QPushButton("Tout sauvegarder")
        self.run_all_button.setObjectName("secondary")
        self.run_all_button.setToolTip(
            "Copier maintenant chaque dossier suivi dont la clé est branchée"
        )
        self.run_all_button.clicked.connect(self.run_all)
        if protections is None:
            self.run_all_button.hide()
        header.addWidget(self.run_all_button, 0, Qt.AlignmentFlag.AlignBottom)
        self.refresh_button = QPushButton("Actualiser")
        self.refresh_button.setObjectName("secondary")
        self.refresh_button.setToolTip("Relire le catalogue et les supports branchés")
        self.refresh_button.clicked.connect(self.refresh)
        header.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignBottom)
        outer.addLayout(header)

        self.headline = label("", "headline")
        self.headline_detail = label("", "muted", wrap=True)
        outer.addWidget(card(self.headline, self.headline_detail))

        self.run_text = label("", wrap=True)
        self.stop_run_button = _small("Arrêter après le fichier en cours")
        self.stop_run_button.clicked.connect(self.stop_run)
        running = QHBoxLayout()
        running.addWidget(self.run_text, 1)
        running.addWidget(self.stop_run_button)
        self.run_box = card(running)
        self.run_box.hide()
        outer.addWidget(self.run_box)
        self.result_text = label("", wrap=True)
        self.result_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.result_box = card(self.result_text)
        self.result_box.hide()
        outer.addWidget(self.result_box)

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
        followed = [folder for folder in overview.folders if not folder.stopped]
        stopped = len(overview.folders) - len(followed)
        detail = (
            f"{texts.plural(len(followed), 'dossier suivi', 'dossiers suivis')}"
            f" sur {texts.plural(drive_count, 'support')}"
        )
        if stopped:
            detail += f" · {texts.plural(stopped, 'suivi arrêté', 'suivis arrêtés')}"
        if overview.attention:
            detail += f" · {texts.plural(len(overview.attention), 'point')} à voir"
        if overview.protection is Protection.NOTHING and not stopped:
            detail = "Aucun dossier n'est encore suivi par SyncForge."
        self.headline_detail.setText(detail)

        clear(self.folders)
        self.run_buttons, self.stop_buttons, self.resume_buttons = {}, {}, {}
        ordered = sorted(overview.folders, key=lambda folder: folder.stopped)
        for index, folder in enumerate(ordered):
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
        self._enable()

    def _folder(self, folder: FolderFacts, now: datetime) -> QWidget:
        top = QHBoxLayout()
        top.addWidget(label(folder.name, "section", wrap=True), 1)
        top.addWidget(label(texts.POLICY[folder.policy], "badge"))
        lines: list[QWidget] = [
            label(f"{folder.source}  →  « {folder.drive_label} »", "muted", wrap=True)
        ]
        if folder.stopped:
            lines.append(label(texts.stopped_state(folder, now), "muted", wrap=True))
            if self._protections is not None:
                resume = _small("Reprendre le suivi")
                resume.clicked.connect(lambda _=False, name=folder.name: self.resume(name))
                self.resume_buttons[folder.name] = resume
                lines.append(self._buttons(resume))
            return card(top, *lines)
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
        if self._protections is not None:
            run = _small("Sauvegarder maintenant", "primary")
            run.clicked.connect(lambda _=False, name=folder.name: self.run_now([name]))
            run.setProperty("ready", folder.drive_connected)
            if not folder.drive_connected:
                run.setToolTip(f"Branchez la clé « {folder.drive_label} »")
            stop = _small("Arrêter le suivi")
            stop.clicked.connect(lambda _=False, facts=folder: self.stop_following(facts))
            self.run_buttons[folder.name] = run
            self.stop_buttons[folder.name] = stop
            lines.append(self._buttons(run, stop))
        return card(top, *lines)

    @staticmethod
    def _buttons(*buttons: QPushButton) -> QWidget:
        """One under the other, full width: a card is too narrow for two side by side."""
        column = QWidget()
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(8)
        for button in buttons:
            layout.addWidget(button)
        return column

    # ----- Copy now, stop, resume (09 g) --------------------------------------------------

    def _ready(self) -> list[str]:
        if self.overview is None:
            return []
        return [f.name for f in self.overview.folders if not f.stopped and f.drive_connected]

    def _enable(self) -> None:
        idle = self.running is None
        self.protect_button.setEnabled(idle)
        self.refresh_button.setEnabled(idle)
        self.run_all_button.setEnabled(idle and bool(self._ready()))
        for button in self.run_buttons.values():
            button.setEnabled(idle and bool(button.property("ready")))
        for button in (*self.stop_buttons.values(), *self.resume_buttons.values()):
            button.setEnabled(idle)

    def run_all(self) -> None:
        self.run_now(self._ready())

    def run_now(self, names: list[str]) -> None:
        """Copy these folders now, one after the other, in the background."""
        if self._protections is None or self.running is not None or not names:
            return
        self._queue = list(names)
        self._outcomes = []
        self._stop = StopRequest()
        self.result_box.hide()
        self._next()

    def _next(self) -> None:
        protections = self._protections
        assert protections is not None
        if not self._queue or self._stop.is_cancellation_requested:
            self._finish()
            return
        name = self._queue.pop(0)
        self.running = name
        self._progress = progress = Progress()
        stop = self._stop
        self.stop_run_button.setEnabled(True)
        self.run_box.show()
        self._show_progress()
        self._enable()
        self._timer.start()
        self._run(lambda: protections.run_now(name, progress, stop), self._ran)

    def _ran(self, result: object) -> None:
        name = self.running
        if isinstance(result, RunOutcome):
            self._outcomes.append(texts.run_outcome(result))
        elif isinstance(result, SyncForgeError):
            self._outcomes.append(f"« {name} » : {result.message}")
        elif isinstance(result, Exception):
            self._outcomes.append(f"« {name} » : erreur inattendue ({result}).")
        self._next()

    def _finish(self) -> None:
        self._timer.stop()
        self.running = None
        self._queue = []
        self.run_box.hide()
        self.result_text.setText("\n".join(self._outcomes))
        self.result_box.setVisible(bool(self._outcomes))
        self.refresh()

    def _show_progress(self) -> None:
        if self.running is None:
            return
        read = texts.plural(self._progress.done, "fichier lu", "fichiers lus")
        waiting = f" · encore {len(self._queue)} après" if self._queue else ""
        stopping = " · arrêt demandé" if self._stop.is_cancellation_requested else ""
        self.run_text.setText(f"Copie de « {self.running} » en cours… {read}{waiting}{stopping}")

    def stop_run(self) -> None:
        """Stop after the file in progress; the folders still waiting are not copied."""
        self._stop.request()
        self.stop_run_button.setEnabled(False)
        self._show_progress()

    def _say(self, text: str) -> None:
        self.result_text.setText(text)
        self.result_box.show()

    def stop_following(self, folder: FolderFacts) -> None:
        if self._protections is None or self.running is not None:
            return
        if not self._confirm(
            f"Arrêter de suivre « {folder.name} » ?", texts.stop_following_text(folder)
        ):
            return
        try:
            self._protections.stop_following(folder.name)
        except SyncForgeError as error:
            self._say(error.message)
            return
        self.refresh()
        self._say(f"« {folder.name} » n'est plus suivi. Ses copies restent sur la clé.")

    def resume(self, name: str) -> None:
        if self._protections is None or self.running is not None:
            return
        try:
            self._protections.resume(name)
        except SyncForgeError as error:
            self._say(error.message)
            return
        self.refresh()
        self._say(f"« {name} » est de nouveau suivi.")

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
