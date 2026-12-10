"""Décisions page: conflicts and deletions waiting for the owner (UI-13, UI-14, D09.3).

The first page that acts. Every action shows what it will do in a confirmation
window whose default answer is Cancel; the work itself is done by
``infrastructure.decisions`` with the lab's protections.
"""

import tempfile
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from syncforge.application.errors import SyncForgeError
from syncforge.domain.enums import ConflictChoice
from syncforge.domain.paths import RelativePath
from syncforge.infrastructure.decisions import (
    ConflictView,
    Decisions,
    DeletionProposal,
    FileState,
    FolderView,
    Outcome,
    Side,
)
from syncforge.interfaces.desktop import texts
from syncforge.interfaces.desktop.background import Runner
from syncforge.interfaces.desktop.widgets import card, clear, label

type Confirm = Callable[[str, str], bool]
LISTED = 15


def ask(title: str, text: str) -> bool:
    """A confirmation window; Cancel is the default answer."""
    box = QMessageBox()
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(title)
    box.setText(title)
    box.setInformativeText(text)
    confirm = box.addButton("Confirmer", QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton("Annuler", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    return box.clickedButton() is confirm


def open_file(path: Path) -> None:
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def _button(text: str, name: str = "secondary") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    return button


class DecisionsPage(QScrollArea):
    def __init__(
        self,
        service: Decisions,
        run: Runner,
        clock: Callable[[], datetime],
        *,
        confirm: Confirm = ask,
        opener: Callable[[Path], None] = open_file,
        copies: Path | None = None,
        on_deletions: Callable[[str, int], object] | None = None,
    ) -> None:
        super().__init__()
        self._on_deletions = on_deletions
        """Told how many deletions of a folder wait, each time it is known (09 g)."""
        self._service = service
        self._run = run
        self._clock = clock
        self._confirm = confirm
        self._open = opener
        self._copies = copies or Path(tempfile.gettempdir()) / "SyncForge copies"
        self._proposals: dict[str, DeletionProposal] = {}
        self._checks: dict[str, list[tuple[QCheckBox, RelativePath]]] = {}
        self._actions: list[QPushButton] = []
        self._found: dict[str, QVBoxLayout] = {}
        self.busy = False
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        self.setWidget(body)
        outer = QVBoxLayout(body)
        outer.setContentsMargins(36, 28, 36, 28)
        outer.setSpacing(18)
        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.addWidget(label("Décisions", "title"))
        titles.addWidget(
            label("Ce que SyncForge ne décide jamais seul : à vous de choisir.", "muted")
        )
        header.addLayout(titles, 1)
        self.refresh_button = _button("Actualiser")
        self.refresh_button.clicked.connect(self.refresh)
        header.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignBottom)
        outer.addLayout(header)
        self.status = label("", "muted", wrap=True)
        self.status.hide()
        outer.addWidget(self.status)
        outer.addWidget(label("Conflits", "section"))
        self.conflicts = QVBoxLayout()
        self.conflicts.setSpacing(14)
        outer.addLayout(self.conflicts)
        outer.addWidget(label("Suppressions à confirmer", "section"))
        outer.addWidget(
            label(
                "Un fichier supprimé d'un côté n'est jamais effacé de l'autre sans votre accord :"
                " il va dans une corbeille SyncForge, d'où il peut être récupéré.",
                "muted",
                wrap=True,
            )
        )
        self.folders = QVBoxLayout()
        self.folders.setSpacing(14)
        outer.addLayout(self.folders)
        outer.addStretch(1)

    # ----- Reading -----------------------------------------------------------------------

    def refresh(self) -> None:
        if self.busy:
            return
        self._actions = []
        self._proposals.clear()
        self._checks.clear()
        self._found.clear()
        clear(self.conflicts)
        clear(self.folders)
        try:
            conflicts = self._service.conflicts()
            folders = self._service.folders()
        except SyncForgeError as error:
            self._say(f"Lecture impossible : {error.message}", "warning")
            return
        for conflict in conflicts:
            self.conflicts.addWidget(self._conflict(conflict))
        if not conflicts:
            self.conflicts.addWidget(label("Aucun conflit.", "muted"))
        for folder in folders:
            self.folders.addWidget(self._folder(folder))
        if not folders:
            self.folders.addWidget(label("Aucun miroir ni dossier dans les deux sens.", "muted"))
        self._enable(True)

    def _say(self, text: str, style: str) -> None:
        self.status.setText(text)
        self.status.setObjectName(style)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.show()

    def _enable(self, enabled: bool) -> None:
        self.refresh_button.setEnabled(enabled)
        for button in self._actions:
            button.setEnabled(enabled and bool(button.property("possible")))

    def _action(self, button: QPushButton, possible: bool) -> QPushButton:
        button.setProperty("possible", possible)
        button.setEnabled(possible)
        self._actions.append(button)
        return button

    # ----- Conflicts --------------------------------------------------------------------

    def _side(self, title: str, state: FileState | None, missing: str) -> QVBoxLayout:
        column = QVBoxLayout()
        column.setSpacing(4)
        column.addWidget(label(title, "section"))
        if state is None:
            column.addWidget(label(missing, "muted", wrap=True))
        else:
            column.addWidget(label(texts.size(state.size_bytes)))
            when = texts.moment(state.modified_at, self._clock())
            column.addWidget(label(f"modifié {when}", "muted", wrap=True))
        return column

    def _conflict(self, view: ConflictView) -> QWidget:
        parts: list[QWidget | QHBoxLayout | QGridLayout] = [
            label(str(view.path), "section", wrap=True),
            label(f"Dans « {view.folder} »", "muted"),
            label(
                "Ce fichier a été modifié différemment sur ce PC et sur la clé. Sa"
                " synchronisation attend votre choix ; les deux versions sont gardées.",
                wrap=True,
            ),
        ]
        sides = QGridLayout()
        sides.setHorizontalSpacing(24)
        drive_title = f"Sur la clé « {view.drive_label} »"
        sides.addLayout(self._side("Sur ce PC", view.computer, "absent"), 0, 0)
        sides.addLayout(
            self._side(
                drive_title,
                view.drive,
                "absent" if view.drive_connected else "clé débranchée",
            ),
            0,
            1,
        )
        for column, (side, state) in enumerate(
            ((Side.COMPUTER, view.computer), (Side.DRIVE, view.drive))
        ):
            button = self._action(_button("Ouvrir une copie"), state is not None)
            button.setToolTip("Ouvre une copie temporaire : l'original n'est jamais modifié")
            button.clicked.connect(lambda _=False, s=side: self._view_copy(view, s))
            sides.addWidget(button, 1, column, Qt.AlignmentFlag.AlignLeft)
        sides.setColumnStretch(0, 1)
        sides.setColumnStretch(1, 1)
        parts.append(sides)
        parts.append(
            label(
                "Les dates sont là pour vous aider : SyncForge ne choisit jamais d'après la date.",
                "muted",
                wrap=True,
            )
        )
        if not view.drive_connected:
            parts.append(label(f"Branchez la clé « {view.drive_label} » pour trancher.", "warning"))
        choices = QHBoxLayout()
        for choice, text in (
            (ConflictChoice.PC, "Garder la version du PC"),
            (ConflictChoice.KEY, "Garder la version de la clé"),
            (ConflictChoice.BOTH, "Garder les deux"),
        ):
            button = self._action(_button(text), view.drive_connected)
            button.clicked.connect(lambda _=False, c=choice: self._resolve(view, c))
            choices.addWidget(button)
        choices.addStretch(1)
        parts.append(choices)
        return card(*parts)

    def _view_copy(self, view: ConflictView, side: Side) -> None:
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
        try:
            copy = self._service.copy_for_viewing(
                view.folder, view.path, side, self._copies / stamp
            )
        except (SyncForgeError, OSError) as error:
            self._say(f"Impossible d'ouvrir une copie : {error}", "warning")
            return
        self._open(copy)

    def _resolve(self, view: ConflictView, choice: ConflictChoice) -> None:
        name = view.path.name
        stem, dot, ext = name.rpartition(".")
        today = self._clock().astimezone(UTC).strftime("%Y-%m-%d")
        renamed = f"{stem} (key {today}).{ext}" if dot and stem else f"{name} (key {today})"
        text = {
            ConflictChoice.PC: (
                f"La version du PC remplacera celle de la clé « {view.drive_label} ».\n"
                "La version de la clé est gardée sur la clé, dans SyncForge Versions."
            ),
            ConflictChoice.KEY: (
                "La version de la clé remplacera celle du PC.\n"
                "La version du PC est gardée dans le dossier SyncForge de ce PC (Sync versions)."
            ),
            ConflictChoice.BOTH: (
                "Les deux versions sont gardées, des deux côtés.\n"
                f"La version de la clé prend le nom « {renamed} »."
            ),
        }[choice]
        if not self._confirm(f"Conflit sur {name}", text):
            return

        def work() -> object:
            return self._service.resolve(view.folder, view.path, choice)

        self._start(work, f"Conflit sur {name} réglé.")

    # ----- Deletions --------------------------------------------------------------------

    def _folder(self, folder: FolderView) -> QWidget:
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        top = QHBoxLayout()
        top.addWidget(label(folder.name, "section", wrap=True), 1)
        top.addWidget(label(texts.POLICY[folder.policy], "badge"))
        column.addLayout(top)
        column.addWidget(label(f"Avec la clé « {folder.drive_label} »", "muted"))
        search = self._action(_button("Chercher les suppressions"), folder.drive_connected)
        search.setToolTip("Compare les deux côtés ; rien n'est modifié")
        search.clicked.connect(lambda: self._search(folder))
        if not folder.drive_connected:
            column.addWidget(
                label(f"Branchez la clé « {folder.drive_label} » pour chercher.", "muted")
            )
        column.addWidget(search, 0, Qt.AlignmentFlag.AlignLeft)
        found = QVBoxLayout()
        found.setSpacing(6)
        column.addLayout(found)
        self._found[folder.name] = found
        return card(holder)

    def _search(self, folder: FolderView) -> None:
        def work() -> object:
            return self._service.find_deletions(folder.name)

        def done(result: object) -> None:
            if isinstance(result, DeletionProposal):
                self._show_proposal(result)

        self._start(work, None, then=done)

    def _show_proposal(self, proposal: DeletionProposal) -> None:
        if self._on_deletions is not None:
            self._on_deletions(proposal.folder, len(proposal.deletions))
        found = self._found[proposal.folder]
        clear(found)
        self._proposals[proposal.folder] = proposal
        others = _other_changes(proposal)
        if not proposal.deletions:
            found.addWidget(label("Aucune suppression à confirmer.", "good"))
            if others:
                found.addWidget(label(f"Au prochain passage : {others}.", "muted", wrap=True))
            return
        found.addWidget(
            label(
                texts.plural(
                    len(proposal.deletions), "suppression à confirmer", "suppressions à confirmer"
                ),
                "warning",
            )
        )
        boxes: list[tuple[QCheckBox, RelativePath]] = []
        for deletion in proposal.deletions:
            where = (
                "supprimé de ce PC"
                if deletion.deleted_on is Side.COMPUTER
                else ("supprimé de la clé")
            )
            box = QCheckBox(f"{deletion.path}  ({where})")
            box.setChecked(True)
            found.addWidget(box)
            boxes.append((box, deletion.path))
        self._checks[proposal.folder] = boxes
        if others:
            found.addWidget(label(f"Le même passage fera aussi : {others}.", "muted", wrap=True))
        send = self._action(_button("", "primary"), True)
        found.addWidget(send, 0, Qt.AlignmentFlag.AlignLeft)

        def count() -> None:
            chosen = sum(1 for box, _ in boxes if box.isChecked())
            send.setText(f"Envoyer à la corbeille ({chosen})")
            send.setProperty("possible", chosen > 0)
            send.setEnabled(chosen > 0 and not self.busy)

        for box, _ in boxes:
            box.toggled.connect(lambda _=False: count())
        count()
        send.clicked.connect(lambda: self._send(proposal))

    def _send(self, proposal: DeletionProposal) -> None:
        chosen = [path for box, path in self._checks[proposal.folder] if box.isChecked()]
        if not chosen:
            return
        self._confirm_and_apply(proposal, chosen)

    def _confirm_and_apply(
        self, proposal: DeletionProposal, chosen: Sequence[RelativePath]
    ) -> None:
        sides = {d.path: d.deleted_on for d in proposal.deletions}
        lines = [f"• {path}" for path in chosen[:LISTED]]
        if len(chosen) > LISTED:
            lines.append(f"… et {len(chosen) - LISTED} autres")
        to_key_trash = sum(1 for p in chosen if sides[p] is Side.COMPUTER)
        to_pc_trash = len(chosen) - to_key_trash
        where: list[str] = []
        if to_key_trash:
            where.append(
                f"{texts.plural(to_key_trash, 'copie')} de la clé iront dans SyncForge Trash,"
                " sur la clé."
            )
        if to_pc_trash:
            where.append(
                f"{texts.plural(to_pc_trash, 'fichier')} de ce PC iront dans le dossier"
                " SyncForge de ce PC (Sync trash)."
            )
        kept = len(proposal.deletions) - len(chosen)
        text = "\n".join(lines) + "\n\n" + "\n".join(where)
        text += "\nRien n'est effacé : tout reste récupérable."
        if kept:
            text += (
                f"\n{texts.plural(kept, 'fichier non coché', 'fichiers non cochés')} :"
                " gardé(s) des deux côtés, reproposé(s) la prochaine fois."
            )
        others = _other_changes(proposal)
        if others:
            text += f"\nLe même passage fera aussi : {others}."
        title = (
            f"Envoyer {texts.plural(len(chosen), 'fichier')} à la corbeille ({proposal.folder}) ?"
        )
        if not self._confirm(title, text):
            return

        def work() -> object:
            return self._service.apply(proposal, chosen)

        def told(result: object) -> None:
            if self._on_deletions is not None and isinstance(result, Outcome) and result.done:
                self._on_deletions(proposal.folder, len(proposal.deletions) - len(chosen))

        self._start(work, f"« {proposal.folder} » : passage terminé.", after=told)

    # ----- Running ----------------------------------------------------------------------

    def _start(
        self,
        work: Callable[[], object],
        success: str | None,
        *,
        then: Callable[[object], None] | None = None,
        after: Callable[[object], None] | None = None,
    ) -> None:
        self.busy = True
        self._enable(False)
        self._say("En cours… Ne débranchez pas la clé.", "muted")

        def done(result: object) -> None:
            self.busy = False
            if isinstance(result, SyncForgeError):
                self._say(f"Rien n'a été fait : {result.message}", "warning")
                self._enable(True)
                return
            if isinstance(result, Exception):
                self._say(f"Erreur inattendue : {result}", "warning")
                self._enable(True)
                return
            if then is not None:
                self.status.hide()
                self._enable(True)
                then(result)
                return
            if after is not None:
                after(result)
            self.refresh()
            if isinstance(result, Outcome) and not result.done:
                detail = f"{result.message}"
                if result.failed:
                    detail += f" {texts.plural(result.failed, 'fichier')} en échec."
                self._say(f"Terminé avec des problèmes : {detail}", "warning")
            elif isinstance(result, Outcome) and result.renamed is not None:
                self._say(
                    f"{success} La version de la clé s'appelle maintenant « {result.renamed} ».",
                    "good",
                )
            elif isinstance(result, Outcome) and result.trashed:
                trashed = texts.plural(result.trashed, "fichier envoyé", "fichiers envoyés")
                self._say(f"{success} {trashed} à la corbeille.", "good")
            elif success:
                self._say(success, "good")

        self._run(work, done)


def _other_changes(proposal: DeletionProposal) -> str:
    parts: list[str] = []
    if proposal.to_drive:
        parts.append(
            f"{texts.plural(proposal.to_drive, 'fichier copié', 'fichiers copiés')} vers la clé"
        )
    if proposal.to_computer:
        parts.append(
            f"{texts.plural(proposal.to_computer, 'fichier copié', 'fichiers copiés')} vers ce PC"
        )
    if proposal.moved:
        parts.append(texts.plural(proposal.moved, "déplacement"))
    if proposal.conflicts:
        parts.append(f"{texts.plural(proposal.conflicts, 'conflit')} mis en attente")
    return ", ".join(parts)
