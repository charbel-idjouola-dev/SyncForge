"""Supports page: each drive in detail (UI-08, UI-09), and its actions (09 j, D09-d).

"Vérifier maintenant" reads every copy back, in the background, and can be stopped;
"Vérification automatique" sets how often the automatic passes check the drive;
"Nettoyer…" lists the old versions the rules allow to delete, then asks; "Renommer…"
changes the name SyncForge shows. The judgements are made below the interface.
"""

from collections.abc import Callable
from datetime import datetime, timedelta

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from syncforge.application.drives import (
    CHECK_CHOICES,
    CheckOutcome,
    CleanupOutcome,
    CleanupPreview,
    Connection,
    DriveDetail,
    DrivesView,
)
from syncforge.application.errors import SyncForgeError
from syncforge.application.first_run import Progress, StopRequest
from syncforge.domain.enums import SpaceLevel
from syncforge.domain.identifiers import VolumeId
from syncforge.infrastructure.drive_care import DriveCare
from syncforge.interfaces.desktop import texts
from syncforge.interfaces.desktop.background import Runner, immediately
from syncforge.interfaces.desktop.drive_dialogs import CleanupDialog, RenameDialog
from syncforge.interfaces.desktop.widgets import card, clear, label

PROBLEMS_SHOWN = 10
POLL_MS = 200


def _small(text: str, name: str = "secondary") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    return button


class DrivesPage(QScrollArea):
    def __init__(
        self,
        load: Callable[[], DrivesView],
        clock: Callable[[], datetime],
        parent: QWidget | None = None,
        *,
        care: DriveCare | None = None,
        run: Runner = immediately,
        other_work: Callable[[], bool] = lambda: False,
    ) -> None:
        super().__init__(parent)
        self._load = load
        self._clock = clock
        self._care = care
        self._run = run
        self._other_work = other_work
        """True while a copy, a restore or a decision runs elsewhere in the window."""
        self.busy: str | None = None
        """What this page is doing now (a check, a clean-up), if anything."""
        self._progress = Progress()
        self._stop = StopRequest()
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._show_progress)
        self.check_buttons: dict[VolumeId, QPushButton] = {}
        self.cleanup_buttons: dict[VolumeId, QPushButton] = {}
        self.rename_buttons: dict[VolumeId, QPushButton] = {}
        self.check_boxes: dict[VolumeId, QComboBox] = {}
        self._label = ""
        self.cleanup_dialog: CleanupDialog | None = None
        self.rename_dialog: RenameDialog | None = None
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        self.setWidget(body)
        outer = QVBoxLayout(body)
        outer.setContentsMargins(36, 28, 36, 28)
        outer.setSpacing(18)
        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.addWidget(label("Supports", "title"))
        titles.addWidget(label("Clés USB et disques qui reçoivent vos copies", "muted"))
        header.addLayout(titles, 1)
        self.refresh_button = QPushButton("Actualiser")
        self.refresh_button.setObjectName("secondary")
        self.refresh_button.setToolTip("Relire le catalogue et les supports branchés")
        self.refresh_button.clicked.connect(self.refresh)
        header.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignBottom)
        outer.addLayout(header)
        self.run_text = label("", wrap=True)
        self.stop_button = _small("Arrêter après le fichier en cours")
        self.stop_button.clicked.connect(self.stop)
        running = QHBoxLayout()
        running.addWidget(self.run_text, 1)
        running.addWidget(self.stop_button)
        self.run_box = card(running)
        self.run_box.hide()
        outer.addWidget(self.run_box)
        self.result_text = label("", wrap=True)
        self.result_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.hide_result_button = _small("Masquer")
        self.hide_result_button.setToolTip("Masquer ce bilan")
        self.hide_result_button.clicked.connect(self.hide_result)
        result = QHBoxLayout()
        result.addWidget(self.result_text, 1)
        result.addWidget(self.hide_result_button, 0, Qt.AlignmentFlag.AlignTop)
        self.result_box = card(result)
        self.result_box.hide()
        outer.addWidget(self.result_box)
        self.cards = QVBoxLayout()
        self.cards.setSpacing(16)
        outer.addLayout(self.cards)
        outer.addStretch(1)
        self.view: DrivesView | None = None

    def refresh(self) -> None:
        view = self._load()
        now = self._clock()
        self.view = view
        self.check_buttons, self.cleanup_buttons = {}, {}
        self.rename_buttons, self.check_boxes = {}, {}
        clear(self.cards)
        for detail in view.drives:
            self.cards.addWidget(self._drive(detail, now))
        if not view.drives:
            self.cards.addWidget(
                card(
                    label("Aucun support préparé", "section"),
                    label(
                        "Un support apparaît ici dès qu'il a été préparé pour SyncForge.",
                        "muted",
                        wrap=True,
                    ),
                )
            )
        if view.others:
            lines = [label("Autres supports branchés", "section")]
            for other in view.others:
                size = (
                    "" if other.capacity_bytes is None else f" · {texts.size(other.capacity_bytes)}"
                )
                name = f" « {other.label} »" if other.label else ""
                lines.append(
                    label(
                        f"{other.mount_point}{name}{size} : pas préparé pour SyncForge",
                        "muted",
                        wrap=True,
                    )
                )
            self.cards.addWidget(card(*lines))
        self._enable()

    def _drive(self, detail: DriveDetail, now: datetime) -> QWidget:
        record = detail.record
        parts: list[QWidget | QHBoxLayout | QGridLayout] = []
        top = QHBoxLayout()
        top.addWidget(label(f"« {record.label} »", "title"), 1)
        place = texts.connection_place(
            record.mount_point, recognised=record.connection is Connection.RECOGNISED
        )
        style = {
            Connection.RECOGNISED: "good",
            Connection.UNCERTAIN: "warning",
            Connection.AWAY: "muted",
        }[record.connection]
        top.addWidget(label(place[0].upper() + place[1:], style), 0, Qt.AlignmentFlag.AlignVCenter)
        parts.append(top)
        note = texts.CONNECTION_NOTE[record.connection.value]
        if note:
            parts.append(label(note, style if style == "warning" else "muted", wrap=True))
        if self._care is not None:
            parts.append(self._actions(detail))

        if detail.used_bytes is not None and record.capacity_bytes:
            ratio = detail.used_bytes / record.capacity_bytes
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setValue(round(ratio * 1000))
            bar.setTextVisible(False)
            bar.setAccessibleName(f"Espace utilisé : {round(ratio * 100)} %")
            bar.setProperty("level", "normal" if detail.space is None else detail.space.value)
            space = (
                f"{texts.size(detail.used_bytes)} utilisés sur {texts.size(record.capacity_bytes)}"
                f" · {round(ratio * 100)} %"
            )
            if detail.space not in (None, SpaceLevel.NORMAL):
                space += f" · {texts.SPACE[detail.space]}"
            parts += [label(space, wrap=True), bar, label(texts.THRESHOLDS, "muted", wrap=True)]
        elif record.connection is Connection.AWAY:
            seen = (
                "jamais vu depuis sa préparation"
                if record.last_seen_at is None
                else f"vu pour la dernière fois {texts.moment(record.last_seen_at, now)}"
            )
            parts.append(
                label(f"Espace inconnu tant qu'il est débranché · {seen}", "muted", wrap=True)
            )

        facts = QGridLayout()
        facts.setHorizontalSpacing(24)
        facts.setVerticalSpacing(10)
        check = record.last_check
        rows = [
            ("Système de fichiers", texts.file_system(record.file_system, detail.max_file_bytes)),
            (
                "Dernière vérification",
                "jamais vérifié"
                if check is None
                else texts.check_summary(
                    check.at, check.verified, check.damaged, check.missing, now
                ),
            ),
            (
                "Vérification automatique",
                "non" if record.check_every is None else texts.period(record.check_every),
            ),
            ("Préparé pour SyncForge", texts.moment(record.enrolled_at, now)),
        ]
        box = self.check_boxes.get(record.volume_id)
        for index, (name, value) in enumerate(rows):
            cell = QVBoxLayout()
            cell.setSpacing(2)
            cell.addWidget(label(name, "muted"))
            if name == "Vérification automatique" and box is not None:
                cell.addWidget(box, 0, Qt.AlignmentFlag.AlignLeft)  # set it here (09 j)
            else:
                cell.addWidget(label(value, wrap=True))
            facts.addLayout(cell, index // 2, index % 2)
        facts.setColumnStretch(0, 1)
        facts.setColumnStretch(1, 1)
        parts.append(facts)

        parts.append(label("Contenu", "section"))
        for content in detail.contents:
            line = QHBoxLayout()
            line.addWidget(
                label(f"{content.folder.name} · {texts.POLICY[content.folder.policy]}", wrap=True),
                1,
            )
            line.addWidget(
                label(
                    f"{texts.plural(content.files, 'fichier')} · {texts.size(content.bytes)}",
                    "muted",
                )
            )
            parts.append(line)
        if not detail.contents:
            parts.append(label("Aucun dossier suivi sur ce support.", "muted"))
        old = QHBoxLayout()
        old.addWidget(label("Anciennes versions et fichiers mis de côté", wrap=True), 1)
        kept = texts.plural(detail.old_versions, "copie")
        old.addWidget(
            label(
                f"{kept} · {texts.size(detail.old_bytes)}" if detail.old_versions else "aucune",
                "muted",
            )
        )
        parts.append(old)
        if detail.protected_versions:
            parts.append(
                label(
                    texts.plural(
                        detail.protected_versions, "version protégée", "versions protégées"
                    )
                    + " : jamais supprimées par un nettoyage",
                    "muted",
                    wrap=True,
                )
            )

        parts.append(label("Nettoyage", "section"))
        if detail.cleanup_copies:
            parts.append(
                label(
                    "Les règles de conservation permettent de supprimer "
                    + texts.plural(detail.cleanup_copies, "ancienne version", "anciennes versions")
                    + f" ({texts.size(detail.cleanup_bytes)})."
                    " Les versions actuelles et protégées ne sont jamais supprimées."
                    + (
                        " Rien n'est supprimé sans votre accord : « Nettoyer… » montre la liste."
                        if self._care is not None
                        else " Rien n'est supprimé depuis cette page."
                    ),
                    wrap=True,
                )
            )
        else:
            parts.append(
                label(
                    "Rien à nettoyer : les règles gardent toutes les versions.", "muted", wrap=True
                )
            )

        if record.problems:
            count = len(record.problems)
            parts.append(
                label(
                    texts.plural(
                        count, "copie abîmée ou manquante", "copies abîmées ou manquantes"
                    ),
                    "warning",
                )
            )
            for path, status in record.problems[:PROBLEMS_SHOWN]:
                parts.append(
                    label(f"{path} : {texts.PROBLEM.get(status, status)}", "muted", wrap=True)
                )
            if count > PROBLEMS_SHOWN:
                parts.append(label(f"… et {count - PROBLEMS_SHOWN} autres", "muted"))
            parts.append(
                label(
                    "Elles ne servent plus. La prochaine sauvegarde recopie les fichiers encore"
                    " présents sur l'ordinateur.",
                    "muted",
                    wrap=True,
                )
            )
        return card(*parts)

    # ----- Actions (09 j) -------------------------------------------------------------------

    def _actions(self, detail: DriveDetail) -> QWidget:
        record = detail.record
        volume_id = record.volume_id
        here = record.connection is Connection.RECOGNISED
        check = _small("Vérifier maintenant", "primary")
        check.setToolTip("Relire chaque copie et comparer son empreinte. Rien n'est modifié.")
        check.setProperty("ready", here)
        check.clicked.connect(lambda: self.verify(volume_id))
        clean = _small("Nettoyer…")
        clean.setProperty("ready", here and detail.cleanup_copies > 0)
        clean.setToolTip(
            "Voir les anciennes versions que les règles permettent de supprimer"
            if detail.cleanup_copies
            else "Rien à nettoyer : les règles gardent toutes les versions"
        )
        clean.clicked.connect(lambda: self.clean(volume_id))
        rename = _small("Renommer…")
        rename.setProperty("ready", True)
        rename.setToolTip("Changer le nom que SyncForge affiche pour ce support")
        rename.clicked.connect(lambda: self.rename(volume_id, record.label))
        if not here:
            reason = (
                "Branchez ce support pour le vérifier"
                if record.connection is Connection.AWAY
                else "Identité pas certaine : SyncForge n'y touche pas"
            )
            check.setToolTip(reason)
            clean.setToolTip(reason)
        box = QComboBox()
        box.setAccessibleName("Vérification automatique")
        choices = list(CHECK_CHOICES)
        if record.check_every is not None and all(p != record.check_every for _, p in choices):
            current = texts.period(record.check_every)
            choices.insert(0, (current[0].upper() + current[1:], record.check_every))
        for text, every in choices:
            box.addItem(text, every)
        box.setCurrentIndex(next(i for i, (_, p) in enumerate(choices) if p == record.check_every))

        def chosen(index: int) -> None:
            self.set_check(volume_id, box.itemData(index))

        box.activated.connect(chosen)
        self.check_buttons[volume_id] = check
        self.cleanup_buttons[volume_id] = clean
        self.rename_buttons[volume_id] = rename
        self.check_boxes[volume_id] = box
        row = QHBoxLayout()
        row.setContentsMargins(0, 4, 0, 4)
        row.setSpacing(8)
        for button in (check, clean, rename):
            row.addWidget(button)
        row.addStretch(1)
        holder = QWidget()
        holder.setLayout(row)
        return holder

    def _enable(self) -> None:
        idle = self.busy is None and not self._other_work()
        self.refresh_button.setEnabled(self.busy is None)
        for button in (
            *self.check_buttons.values(),
            *self.cleanup_buttons.values(),
            *self.rename_buttons.values(),
        ):
            button.setEnabled(idle and bool(button.property("ready")))
        for box in self.check_boxes.values():
            box.setEnabled(self.busy is None)

    def _blocked(self) -> bool:
        if self._care is None or self.busy is not None:
            return True
        if self._other_work():
            self._say("Une autre opération est en cours : réessayez quand elle sera finie.")
            return True
        return False

    def _start(self, text: str, *, stoppable: bool) -> None:
        self.busy = text
        self.run_text.setText(text)
        self.stop_button.setVisible(stoppable)
        self.stop_button.setEnabled(True)
        self.result_box.hide()
        self.run_box.show()
        self._enable()

    def _end(self) -> None:
        self._timer.stop()
        self.busy = None
        self.run_box.hide()
        self._enable()

    def verify(self, volume_id: VolumeId) -> None:
        care = self._care
        if care is None or self._blocked():
            return
        self._progress = progress = Progress()
        self._stop = stop = StopRequest()
        self._label = self._name_of(volume_id)
        self._start(f"Vérification de « {self._label} » en cours…", stoppable=True)
        self._timer.start()
        self._run(lambda: care.verify(volume_id, progress, stop), self._verified)

    def _show_progress(self) -> None:
        if self.busy is None:
            return
        done, total = self._progress.done, self._progress.total
        count = f"{texts.number(done)} sur {texts.number(total)}" if total else texts.number(done)
        stopping = " · arrêt demandé" if self._stop.is_cancellation_requested else ""
        self.run_text.setText(
            f"Vérification de « {self._label} » en cours… {count} copies relues{stopping}"
        )

    def stop(self) -> None:
        """Stop after the file being read; what was checked so far is kept."""
        self._stop.request()
        self.stop_button.setEnabled(False)
        self._show_progress()

    def _verified(self, result: object) -> None:
        self._end()
        self.refresh()
        if isinstance(result, CheckOutcome):
            self._say(texts.check_outcome(result))
        else:
            self._failed(result)

    def set_check(self, volume_id: VolumeId, every: object) -> None:
        care = self._care
        if care is None or self.busy is not None:
            return
        period = every if isinstance(every, timedelta) else None
        try:
            care.set_check_every(volume_id, period)
        except SyncForgeError as error:
            self._say(error.message)
            self.refresh()
            return
        name = self._name_of(volume_id)
        self.refresh()
        if period is None:
            self._say(f"« {name} » ne sera plus vérifié automatiquement.")
        else:
            self._say(
                f"« {name} » sera vérifié automatiquement {texts.period(period)}, lors des"
                " passages automatiques de SyncForge, s'il est branché."
            )

    def clean(self, volume_id: VolumeId) -> None:
        care = self._care
        if care is None or self._blocked():
            return
        self._label = self._name_of(volume_id)
        self._start(
            f"Recherche des anciennes versions de « {self._label} »… Rien n'est supprimé.",
            stoppable=False,
        )
        self._run(lambda: care.cleanup_preview(volume_id), self._previewed(volume_id))

    def _previewed(self, volume_id: VolumeId) -> Callable[[object], None]:
        def done(result: object) -> None:
            self._end()
            if isinstance(result, CleanupPreview):
                self.cleanup_dialog = CleanupDialog(
                    result, lambda preview: self._clean(volume_id, preview), parent=self
                )
                self.cleanup_dialog.open()
            else:
                self._failed(result)

        return done

    def _clean(self, volume_id: VolumeId, preview: CleanupPreview) -> None:
        care = self._care
        if care is None or self._blocked():
            return
        chosen = [line.copy_id for line in preview.lines]
        self._start(f"Nettoyage de « {preview.label} » en cours…", stoppable=False)
        self._run(lambda: care.cleanup(volume_id, chosen), self._cleaned)

    def _cleaned(self, result: object) -> None:
        self._end()
        self.refresh()
        if isinstance(result, CleanupOutcome):
            self._say(texts.cleanup_outcome(result))
        else:
            self._failed(result)

    def rename(self, volume_id: VolumeId, current: str) -> None:
        care = self._care
        if care is None or self.busy is not None:
            return

        def renamed(name: str) -> None:
            self.refresh()
            self._say(f"Le support s'appelle maintenant « {name} » dans SyncForge.")

        self.rename_dialog = RenameDialog(
            current, lambda text: care.rename(volume_id, text), renamed, parent=self
        )
        self.rename_dialog.open()

    def _name_of(self, volume_id: VolumeId) -> str:
        if self.view is not None:
            for detail in self.view.drives:
                if detail.record.volume_id == volume_id:
                    return detail.record.label
        return "ce support"

    def _failed(self, result: object) -> None:
        if isinstance(result, SyncForgeError):
            self._say(result.message)
        elif isinstance(result, Exception):
            self._say(f"Erreur inattendue ({result}).")

    def _say(self, text: str) -> None:
        self.result_text.setText(text)
        self.result_box.show()

    def hide_result(self) -> None:
        self.result_box.hide()
        self.result_text.clear()
