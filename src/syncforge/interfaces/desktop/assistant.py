"""The first-run assistant: protect a folder in five steps (D09.1, UI-01).

1 the folder, 2 the drive, 3 the kind of protection, 4 the simulation (nothing is
written), 5 the first copy, after a confirmation. Every step can go back; closing
before step 5 changes nothing. During the copy the window cannot be closed: the copy
can only be stopped after the file in progress (D09.7).
"""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from syncforge.application.errors import SyncForgeError
from syncforge.application.first_run import (
    DEFAULT_POLICY,
    POLICIES,
    DriveOption,
    Progress,
    Simulation,
    Started,
    StopRequest,
)
from syncforge.domain.enums import SetPolicy
from syncforge.infrastructure.first_run import Choice, FirstRun
from syncforge.interfaces.desktop import texts
from syncforge.interfaces.desktop.background import Runner
from syncforge.interfaces.desktop.decisions_page import Confirm, ask
from syncforge.interfaces.desktop.widgets import label

type Chooser = Callable[[Path], Path | None]
STEPS = 5
POLL_MS = 200


def choose_folder(start: Path) -> Path | None:
    chosen = QFileDialog.getExistingDirectory(None, "Dossier à protéger", str(start))
    return Path(chosen) if chosen else None


def _button(text: str, name: str = "secondary") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    return button


def _step(title: str, intro: str) -> tuple[QWidget, QVBoxLayout]:
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(12)
    layout.addWidget(label(title, "section"))
    layout.addWidget(label(intro, "muted", wrap=True))
    return page, layout


class Assistant(QDialog):
    def __init__(
        self,
        service: FirstRun,
        run: Runner,
        clock: Callable[[], datetime],
        *,
        chooser: Chooser = choose_folder,
        confirm: Confirm = ask,
        on_done: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._run = run
        self._clock = clock
        self._choose = chooser
        self._confirm = confirm
        self._on_done = on_done
        self._folder: Path | None = None
        self._drives: list[DriveOption] = []
        self._simulation: Simulation | None = None
        self._progress = Progress()
        self._stop = StopRequest()
        self.running = False
        self.finished_copy: Started | None = None
        self.setWindowTitle("Protéger un dossier")
        self.setMinimumSize(640, 480)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 20)
        outer.setSpacing(14)
        outer.addWidget(label("Protéger un dossier", "title"))
        self.step_label = label("", "muted")
        outer.addWidget(self.step_label)
        self.pages = QStackedWidget()
        outer.addWidget(self.pages, 1)

        # 1. The folder
        page, layout = _step(
            "1. Quel dossier protéger ?",
            "Choisissez un dossier de cet ordinateur, par exemple Documents ou Photos."
            " SyncForge ne fait que le lire.",
        )
        row = QHBoxLayout()
        self.folder_text = label("Aucun dossier choisi.", "muted", wrap=True)
        row.addWidget(self.folder_text, 1)
        self.folder_button = _button("Choisir un dossier…")
        self.folder_button.clicked.connect(self._pick_folder)
        row.addWidget(self.folder_button)
        layout.addLayout(row)
        layout.addStretch(1)
        self.pages.addWidget(page)

        # 2. The drive
        page, layout = _step(
            "2. Sur quelle clé ?",
            "Branchez la clé USB qui recevra les copies, puis choisissez-la. SyncForge"
            " n'écrit que sur une clé amovible, jamais sur le disque de l'ordinateur.",
        )
        self.drive_list = QListWidget()
        self.drive_list.setWordWrap(True)
        self.drive_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.drive_list.currentRowChanged.connect(self._enable)
        layout.addWidget(self.drive_list, 1)
        self.drives_note = label("", "muted", wrap=True)
        layout.addWidget(self.drives_note)
        self.drives_button = _button("Actualiser la liste")
        self.drives_button.clicked.connect(self._load_drives)
        layout.addWidget(self.drives_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.pages.addWidget(page)

        # 3. The kind of protection
        page, layout = _step(
            "3. Comment le protéger ?",
            "Vous pourrez protéger le même dossier autrement plus tard.",
        )
        self.policy_group = QButtonGroup(self)
        self.policy_buttons: dict[SetPolicy, QRadioButton] = {}
        for policy in POLICIES:
            title, explanation = texts.POLICY_CHOICE[policy]
            button = QRadioButton(title)
            self.policy_group.addButton(button)
            self.policy_buttons[policy] = button
            layout.addWidget(button)
            explained = label(explanation, "muted", wrap=True)
            explained.setContentsMargins(28, 0, 0, 6)
            layout.addWidget(explained)
        self.policy_buttons[DEFAULT_POLICY].setChecked(True)
        layout.addStretch(1)
        self.pages.addWidget(page)

        # 4. The simulation
        page, layout = _step(
            "4. Vérifiez avant de lancer",
            "SyncForge a calculé ce qu'il va faire. Rien n'a encore été écrit.",
        )
        self.simulation_text = label("", wrap=True)
        layout.addWidget(self.simulation_text)
        layout.addStretch(1)
        self.pages.addWidget(page)

        # 5. The first copy
        page, layout = _step(
            "5. Première copie",
            "Laissez la clé branchée pendant la copie.",
        )
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        layout.addWidget(self.bar)
        self.progress_text = label("", "muted")
        layout.addWidget(self.progress_text)
        self.result_text = label("", wrap=True)
        layout.addWidget(self.result_text)
        self.stop_button = _button("Arrêter après le fichier en cours")
        self.stop_button.clicked.connect(self._ask_stop)
        layout.addWidget(self.stop_button, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addStretch(1)
        self.pages.addWidget(page)

        self.problem = label("", "warning", wrap=True)
        self.problem.hide()
        outer.addWidget(self.problem)
        buttons = QHBoxLayout()
        self.cancel_button = _button("Annuler")
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_button)
        buttons.addStretch(1)
        self.back_button = _button("Retour")
        self.back_button.clicked.connect(self._back)
        buttons.addWidget(self.back_button)
        self.next_button = _button("Suivant", "primary")
        self.next_button.clicked.connect(self._next)
        buttons.addWidget(self.next_button)
        outer.addLayout(buttons)

        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._show_progress)
        self._go(0)

    # ----- Navigation -------------------------------------------------------------------

    @property
    def step(self) -> int:
        return self.pages.currentIndex()

    @property
    def policy(self) -> SetPolicy:
        for policy, button in self.policy_buttons.items():
            if button.isChecked():
                return policy
        return DEFAULT_POLICY

    @property
    def drive(self) -> DriveOption | None:
        row = self.drive_list.currentRow()
        if 0 <= row < len(self._drives) and self._drives[row].usable:
            return self._drives[row]
        return None

    def _go(self, step: int) -> None:
        self.pages.setCurrentIndex(step)
        self.step_label.setText(f"Étape {step + 1} sur {STEPS}")
        self.problem.hide()
        if step == 1:
            self._load_drives()
        if step == 3:
            self._simulate()
        self._enable()

    def _enable(self, _: object = None) -> None:
        step = self.step
        ready = {
            0: self._folder is not None,
            1: self.drive is not None,
            2: True,
            3: self._simulation is not None and self._simulation.enough_space,
            4: False,
        }[step]
        self.next_button.setText("Lancer la protection" if step == 3 else "Suivant")
        self.next_button.setEnabled(ready and not self.running)
        self.next_button.setVisible(step < 4)
        self.back_button.setVisible(step < 4)
        self.back_button.setEnabled(step > 0 and not self.running)
        self.cancel_button.setText("Fermer" if step == 4 else "Annuler")
        self.cancel_button.setEnabled(not self.running)
        self.stop_button.setVisible(self.running)

    def _back(self) -> None:
        if self.step > 0:
            self._go(self.step - 1)

    def _next(self) -> None:
        match self.step:
            case 0:
                self._check_folder()
            case 3:
                self._launch()
            case _:
                self._go(self.step + 1)

    def _say(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.show()

    # ----- 1. Folder ----------------------------------------------------------------------

    def _pick_folder(self) -> None:
        chosen = self._choose(self._folder or Path.home())
        if chosen is None:
            return
        self._folder = chosen
        self.folder_text.setText(str(chosen))
        self.problem.hide()
        self._enable()

    def _check_folder(self) -> None:
        assert self._folder is not None
        try:
            self._service.check_folder(self._folder)
        except SyncForgeError as error:
            self._say(error.message)
            return
        self._go(1)

    # ----- 2. Drive -----------------------------------------------------------------------

    def _load_drives(self) -> None:
        try:
            self._drives = self._service.drives()
        except SyncForgeError as error:
            self._drives = []
            self._say(f"Lecture des clés impossible : {error.message}")
        self.drive_list.clear()
        first_usable = -1
        for index, option in enumerate(self._drives):
            item = QListWidgetItem(texts.drive_choice(option))
            if not option.usable:
                item.setFlags(Qt.ItemFlag.NoItemFlags)
            elif first_usable < 0:
                first_usable = index
            self.drive_list.addItem(item)
        if first_usable >= 0:
            self.drive_list.setCurrentRow(first_usable)
        self.drives_note.setText(
            "" if first_usable >= 0 else "Aucune clé utilisable : branchez-en une, puis Actualiser."
        )
        self._enable()

    # ----- 4. Simulation ------------------------------------------------------------------

    def _choice(self) -> Choice:
        drive = self.drive
        assert self._folder is not None and drive is not None
        return Choice(self._folder, drive.mount_point, self.policy)

    def _simulate(self) -> None:
        self._simulation = None
        self.simulation_text.setText("Calcul en cours…")
        choice = self._choice()

        def done(result: object) -> None:
            if isinstance(result, Simulation):
                self._simulation = result
                self.simulation_text.setText("\n".join(texts.simulation_text(result)))
                if not result.enough_space:
                    self._say("Pas assez de place sur la clé : rien ne sera lancé.")
            elif isinstance(result, SyncForgeError):
                self.simulation_text.setText("")
                self._say(result.message)
            elif isinstance(result, BaseException):
                self.simulation_text.setText("")
                self._say(f"Calcul impossible : {result}")
            self._enable()

        self._run(lambda: self._service.simulate(choice), done)

    # ----- 5. First copy ------------------------------------------------------------------

    def _launch(self) -> None:
        simulation = self._simulation
        if simulation is None:
            return
        if not self._confirm(
            "Lancer la protection ?", "\n".join(texts.simulation_text(simulation))
        ):
            return
        choice = self._choice()
        self._progress = Progress()
        self._stop = StopRequest()
        self.running = True
        self._go(4)
        self.bar.setRange(0, max(simulation.total_steps, 1))
        self.bar.setValue(0)
        self.result_text.setText("")
        self._show_progress()
        self._timer.start()
        self._run(lambda: self._service.start(choice, self._progress, self._stop), self._finished)

    def _show_progress(self) -> None:
        total = max(self._progress.total, 1)
        done = self._progress.done
        self.bar.setRange(0, total)
        self.bar.setValue(done)
        self.progress_text.setText(f"{texts.number(done)} fichiers sur {texts.number(total)}")

    def _ask_stop(self) -> None:
        self._stop.request()
        self.stop_button.setEnabled(False)
        self.progress_text.setText("Arrêt demandé : la copie s'arrête après le fichier en cours…")

    def _finished(self, result: object) -> None:
        self._timer.stop()
        self.running = False
        self.stop_button.setEnabled(True)
        if isinstance(result, Started):
            self.finished_copy = result
            self._show_progress()
            if result.done:
                self.bar.setValue(self.bar.maximum())
            self.result_text.setText(texts.started_text(result))
        elif isinstance(result, SyncForgeError):
            self.result_text.setText(f"La protection n'a pas pu être lancée : {result.message}")
        elif isinstance(result, BaseException):
            self.result_text.setText(f"La copie s'est arrêtée sur une erreur : {result}")
        self._enable()
        if self._on_done is not None:
            self._on_done()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.running:
            event.ignore()
            self._say("La copie est en cours : arrêtez-la d'abord, ou attendez la fin.")
            return
        super().closeEvent(event)

    def reject(self) -> None:
        if self.running:
            self._say("La copie est en cours : arrêtez-la d'abord, ou attendez la fin.")
            return
        super().reject()
