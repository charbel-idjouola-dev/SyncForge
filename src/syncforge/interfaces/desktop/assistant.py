"""The first-run assistant: protect folders in five steps (D09.1, UI-01).

1 the folders (one or more, D11-e), 2 the drive, 3 the kind of protection, 4 the
simulation (nothing is written), 5 the first copies, after a confirmation. Every step
can go back; closing before step 5 changes nothing. During the copies the window cannot
be closed: they can only be stopped after the file in progress (D09.7).
"""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import cast

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from syncforge.application.errors import SyncForgeError
from syncforge.application.first_run import (
    DEFAULT_POLICY,
    POLICIES,
    Batch,
    DriveOption,
    Progress,
    Simulation,
    StopRequest,
    all_fit,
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
        self._folders: list[Path] = []
        self._drives: list[DriveOption] = []
        self._simulations: tuple[Simulation, ...] = ()
        self._progress = Progress()
        self._stop = StopRequest()
        self.running = False
        self.outcome: Batch | None = None
        self.setWindowTitle("Protéger des dossiers")
        self.setMinimumSize(640, 480)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 20)
        outer.setSpacing(14)
        outer.addWidget(label("Protéger des dossiers", "title"))
        self.step_label = label("", "muted")
        outer.addWidget(self.step_label)
        self.pages = QStackedWidget()
        outer.addWidget(self.pages, 1)

        # 1. The folder
        page, layout = _step(
            "1. Quels dossiers protéger ?",
            "Ajoutez un ou plusieurs dossiers de cet ordinateur, par exemple Documents et"
            " Photos. Ils seront protégés de la même façon, sur la même clé.",
        )
        self.folder_list = QListWidget()
        self.folder_list.setAccessibleName("Dossiers à protéger")
        self.folder_list.currentRowChanged.connect(self._enable)
        layout.addWidget(self.folder_list, 1)
        row = QHBoxLayout()
        self.folder_button = _button("Ajouter un dossier…")
        self.folder_button.clicked.connect(self._pick_folder)
        row.addWidget(self.folder_button)
        self.remove_button = _button("Retirer de la liste")
        self.remove_button.clicked.connect(self._remove_folder)
        row.addWidget(self.remove_button)
        row.addStretch(1)
        layout.addLayout(row)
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
        self.simulation_text.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(self.simulation_text)
        layout.addWidget(scroll, 1)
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
            0: bool(self._folders),
            1: self.drive is not None,
            2: True,
            3: all_fit(self._simulations),
            4: False,
        }[step]
        self.remove_button.setEnabled(self.folder_list.currentRow() >= 0)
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
        chosen = self._choose(self._folders[-1].parent if self._folders else Path.home())
        if chosen is None:
            return
        if chosen in self._folders:
            self._say("Ce dossier est déjà dans la liste.")
            return
        self._folders.append(chosen)
        self.folder_list.addItem(str(chosen))
        self.folder_list.setCurrentRow(len(self._folders) - 1)
        self.problem.hide()
        self._enable()

    def _remove_folder(self) -> None:
        row = self.folder_list.currentRow()
        if row < 0:
            return
        del self._folders[row]
        self.folder_list.takeItem(row)
        self.problem.hide()
        self._enable()

    def _check_folder(self) -> None:
        try:
            self._service.check_folders(self._folders)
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

    def _choices(self) -> list[Choice]:
        drive = self.drive
        assert drive is not None
        return [Choice(folder, drive.mount_point, self.policy) for folder in self._folders]

    def _simulate(self) -> None:
        self._simulations = ()
        self.simulation_text.setText("Calcul en cours…")
        choices = self._choices()

        def done(result: object) -> None:
            if isinstance(result, tuple):
                self._simulations = cast(tuple[Simulation, ...], result)
                self.simulation_text.setText("\n".join(texts.simulations_text(self._simulations)))
                if not all_fit(self._simulations):
                    self._say("Pas assez de place sur la clé : rien ne sera lancé.")
            elif isinstance(result, SyncForgeError):
                self.simulation_text.setText("")
                self._say(result.message)
            elif isinstance(result, BaseException):
                self.simulation_text.setText("")
                self._say(f"Calcul impossible : {result}")
            self._enable()

        self._run(lambda: self._service.simulate_all(choices), done)

    # ----- 5. First copy ------------------------------------------------------------------

    def _launch(self) -> None:
        simulations = self._simulations
        if not simulations:
            return
        if not self._confirm(
            "Lancer la protection ?", "\n".join(texts.simulations_text(simulations))
        ):
            return
        choices = self._choices()
        self._progress = Progress()
        self._stop = StopRequest()
        self.running = True
        self._go(4)
        self.bar.setRange(0, max(sum(s.total_steps for s in simulations), 1))
        self.bar.setValue(0)
        self.result_text.setText("")
        self._show_progress()
        self._timer.start()
        self._run(
            lambda: self._service.start_all(choices, self._progress, self._stop), self._finished
        )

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
        if isinstance(result, Batch):
            self.outcome = result
            self._show_progress()
            if result.done:
                self.bar.setValue(self.bar.maximum())
            self.result_text.setText(texts.batch_text(result))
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
