"""Restaurer page: bring back files, folders, older versions and deleted files (D09.3).

The owner's choices (D09-c): browse the backup as a tree with a name search; by
default restore into a new folder beside the original (the original place stays
possible, replaced files are set aside first); older versions and deleted files
are part of the page. Nothing is written before a summary is confirmed.
"""

from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path, PurePosixPath

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from syncforge.application.errors import SyncForgeError
from syncforge.application.restore import (
    BackupChoice,
    PointContent,
    RestorableFile,
    RestorePoint,
    matches,
    request_for_version,
    requests_for,
    versions_newest_first,
    without_copy,
)
from syncforge.domain.enums import RestoreAction
from syncforge.domain.paths import RelativePath
from syncforge.domain.recovery import CopyKind, RecoveryCopy
from syncforge.domain.restores import RestoreRequest
from syncforge.infrastructure.restoring import Prepared, Restored, Restorer
from syncforge.interfaces.desktop import texts
from syncforge.interfaces.desktop.background import Runner
from syncforge.interfaces.desktop.decisions_page import Confirm, ask
from syncforge.interfaces.desktop.widgets import card, label

type Chooser = Callable[[Path], Path | None]
PATH_ROLE = Qt.ItemDataRole.UserRole
LISTED = 15
KIND = {
    CopyKind.CURRENT: "dernière copie",
    CopyKind.VERSION: "ancienne version",
    CopyKind.TRASH: "gardée à la suppression",
}


def choose_folder(start: Path) -> Path | None:
    chosen = QFileDialog.getExistingDirectory(None, "Restaurer dans le dossier", str(start))
    return Path(chosen) if chosen else None


def open_folder(path: Path) -> None:
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def _button(text: str, name: str = "secondary") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    return button


class RestorePage(QScrollArea):
    def __init__(
        self,
        service: Restorer,
        run: Runner,
        clock: Callable[[], datetime],
        *,
        confirm: Confirm = ask,
        chooser: Chooser = choose_folder,
        opener: Callable[[Path], None] = open_folder,
        open_versions: Callable[[str, str], object] | None = None,
    ) -> None:
        super().__init__()
        self._open_versions = open_versions
        self._service = service
        self._run = run
        self._clock = clock
        self._confirm = confirm
        self._choose = chooser
        self._open = opener
        self._backups: list[BackupChoice] = []
        self._files: list[RestorableFile] = []
        self._checked: set[RelativePath] = set()
        self._new_folder: Path | None = None
        self._done_folder: Path | None = None
        self.busy = False
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        self.setWidget(body)
        outer = QVBoxLayout(body)
        outer.setContentsMargins(36, 28, 36, 28)
        outer.setSpacing(16)
        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.addWidget(label("Restaurer", "title"))
        titles.addWidget(
            label(
                "Retrouvez un fichier, un dossier, une ancienne version ou un fichier supprimé.",
                "muted",
            )
        )
        header.addLayout(titles, 1)
        self.refresh_button = _button("Actualiser")
        self.refresh_button.clicked.connect(self.refresh)
        header.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignBottom)
        outer.addLayout(header)

        status_row = QHBoxLayout()
        self.status = label("", "muted", wrap=True)
        status_row.addWidget(self.status, 1)
        self.open_button = _button("Ouvrir le dossier")
        self.open_button.clicked.connect(self._open_done)
        status_row.addWidget(self.open_button, 0, Qt.AlignmentFlag.AlignTop)
        outer.addLayout(status_row)
        self.status.hide()
        self.open_button.hide()

        # Which backup
        self.backup_box = QComboBox()
        self.backup_box.currentIndexChanged.connect(self._backup_changed)
        self.origin = label("", "muted", wrap=True)
        self.drive_note = label("", "muted", wrap=True)
        self.empty_note = label("Aucune sauvegarde ni miroir pour l'instant.", "muted")
        # What: some files, or a restore point (09 o, D09-i)
        self.by_files = QRadioButton("Des fichiers ou des versions")
        self.by_point = QRadioButton("Un point de restauration : le dossier à une date")
        self.by_files.setChecked(True)
        what = QButtonGroup(self)
        what.addButton(self.by_files)
        what.addButton(self.by_point)
        self.by_point.toggled.connect(self._mode_changed)
        modes = QHBoxLayout()
        modes.addWidget(self.by_files)
        modes.addWidget(self.by_point)
        modes.addStretch(1)
        self.point_box = QComboBox()
        self.point_box.currentIndexChanged.connect(self._point_changed)
        self.point_note = label("", "muted", wrap=True)
        self._points: list[RestorePoint] = []
        self.point_content: PointContent | None = None
        outer.addWidget(
            card(
                label("Sauvegarde", "section"),
                self.backup_box,
                self.origin,
                self.drive_note,
                modes,
                self.point_box,
                self.point_note,
            )
        )
        outer.addWidget(self.empty_note)

        # Files
        self.search = QLineEdit()
        self.search.setPlaceholderText("Rechercher un fichier par son nom")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter_changed)
        self.deleted_only = QCheckBox("Fichiers supprimés de l'ordinateur seulement")
        self.deleted_only.toggled.connect(self._filter_changed)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Nom", "Taille", "Dernière copie", "Sur l'ordinateur"])
        self.tree.setMinimumHeight(320)
        self.tree.setUniformRowHeights(True)
        header_view = self.tree.header()
        header_view.setStretchLastSection(False)
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3):
            header_view.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemChanged.connect(self._item_changed)
        self.tree.currentItemChanged.connect(self._current_changed)
        self.found = label("", "muted")
        uncheck = _button("Tout décocher")
        uncheck.clicked.connect(self._uncheck_all)
        tools = QHBoxLayout()
        tools.addWidget(self.found, 1)
        tools.addWidget(uncheck)
        outer.addWidget(
            card(
                label("Fichiers", "section"),
                self.search,
                self.deleted_only,
                self.tree,
                tools,
            )
        )

        # Versions of one file
        self.versions_title = label("Versions", "section")
        self.versions_hint = label(
            "Cliquez sur un fichier pour voir ses versions.", "muted", wrap=True
        )
        self.versions = QListWidget()
        self.versions.setMaximumHeight(140)
        self.versions.currentRowChanged.connect(self._version_changed)
        self.version_button = _button("Restaurer cette version")
        self.version_button.clicked.connect(self._restore_version)
        self.history_button = _button("Historique des versions…")
        self.history_button.clicked.connect(self._history)
        self.history_button.setEnabled(False)
        if open_versions is None:
            self.history_button.hide()
        version_row = QHBoxLayout()
        version_row.addWidget(self.version_button)
        version_row.addStretch(1)
        version_row.addWidget(self.history_button)
        outer.addWidget(card(self.versions_title, self.versions_hint, self.versions, version_row))

        # Where
        self.to_new = QRadioButton("Dans un nouveau dossier (conseillé)")
        self.to_original = QRadioButton("À leur place d'origine")
        self.to_new.setChecked(True)
        group = QButtonGroup(self)
        group.addButton(self.to_new)
        group.addButton(self.to_original)
        self.new_path = label("", "muted", wrap=True)
        self.change_button = _button("Choisir un autre dossier…")
        self.change_button.clicked.connect(self._change_folder)
        new_row = QHBoxLayout()
        new_row.addWidget(self.new_path, 1)
        new_row.addWidget(self.change_button)
        outer.addWidget(
            card(
                label("Où restaurer", "section"),
                self.to_new,
                new_row,
                self.to_original,
                label(
                    "À leur place d'origine, un fichier actuel qui serait remplacé est d'abord"
                    " mis à l'abri dans le dossier SyncForge de ce PC (Restore protection).",
                    "muted",
                    wrap=True,
                ),
            )
        )
        self.restore_button = _button("", "primary")
        self.restore_button.clicked.connect(self._restore_checked)
        outer.addWidget(self.restore_button, 0, Qt.AlignmentFlag.AlignLeft)
        outer.addStretch(1)
        self._count()

    # ----- Reading -----------------------------------------------------------------------

    @property
    def current(self) -> BackupChoice | None:
        index = self.backup_box.currentIndex()
        return self._backups[index] if 0 <= index < len(self._backups) else None

    def refresh(self) -> None:
        if self.busy:
            return
        keep = self.current.name if self.current is not None else None
        try:
            backups = self._service.backups()
        except SyncForgeError as error:
            self._say(f"Lecture impossible : {error.message}", "warning")
            return
        self._backups = backups
        self.backup_box.blockSignals(True)
        self.backup_box.clear()
        for choice in backups:
            self.backup_box.addItem(
                f"{choice.name} — {texts.POLICY[choice.policy]}, clé « {choice.drive_label} »"
            )
        names = [b.name for b in backups]
        self.backup_box.setCurrentIndex(names.index(keep) if keep in names else 0)
        self.backup_box.blockSignals(False)
        self.empty_note.setVisible(not backups)
        self._backup_changed()

    def _backup_changed(self) -> None:
        self._checked.clear()
        self._new_folder = None
        choice = self.current
        if choice is None:
            self._files = []
            self.drive_note.setText("")
            self.origin.setText("")
        else:
            try:
                self._files = self._service.files(choice.name)
                self._new_folder = self._service.default_destination(choice.name)
            except SyncForgeError as error:
                self._files = []
                self._say(f"Lecture impossible : {error.message}", "warning")
            self.origin.setText(f"Dossier d'origine : {choice.source_root}")
            if choice.drive_connected:
                self.drive_note.setText(f"Clé « {choice.drive_label} » branchée.")
                self.drive_note.setObjectName("muted")
            else:
                self.drive_note.setText(
                    f"Branchez la clé « {choice.drive_label} » pour restaurer."
                    " Vous pouvez déjà parcourir les fichiers."
                )
                self.drive_note.setObjectName("warning")
            self.drive_note.style().unpolish(self.drive_note)
            self.drive_note.style().polish(self.drive_note)
        self.new_path.setText(str(self._new_folder) if self._new_folder is not None else "")
        self._load_points()

    # ----- Restore points (09 o) ----------------------------------------------------------

    @property
    def point_mode(self) -> bool:
        return self.by_point.isChecked()

    def _mode_changed(self, _: object = None) -> None:
        if not self.busy:
            self._backup_changed()

    def _load_points(self) -> None:
        """In point mode, the files are those of the point chosen; else the backup's."""
        choice = self.current
        self.point_box.setVisible(self.point_mode)
        self.point_note.setVisible(self.point_mode)
        self._points = []
        if self.point_mode and choice is not None:
            try:
                self._points = self._service.points(choice.name)
            except SyncForgeError as error:
                self._say(f"Lecture impossible : {error.message}", "warning")
        now = self._clock()
        self.point_box.blockSignals(True)
        self.point_box.clear()
        for point in self._points:
            self.point_box.addItem(texts.point_choice(point, now))
        self.point_box.blockSignals(False)
        self._point_changed()

    def _point_changed(self, _: object = None) -> None:
        self.point_content = None
        if self.point_mode:
            choice, index = self.current, self.point_box.currentIndex()
            self._files = []
            self._checked.clear()
            if choice is not None and 0 <= index < len(self._points):
                try:
                    content = self._service.point(choice.name, self._points[index].id)
                except SyncForgeError as error:
                    self._say(f"Lecture impossible : {error.message}", "warning")
                else:
                    self.point_content = content
                    self._files = list(content.files)
                    self._checked = {f.path for f in content.files}  # all, uncheck some
            if self.point_content is not None:
                self.point_note.setText(texts.point_note(self.point_content, self._clock()))
            else:
                self.point_note.setText(
                    "Aucun point : un point est créé à chaque sauvegarde réussie."
                )
        self._fill_tree()
        self._show_versions(None)

    def _fill_tree(self) -> None:
        query, deleted_only = self.search.text(), self.deleted_only.isChecked()
        shown = [f for f in self._files if matches(f, query, deleted_only=deleted_only)]
        now = self._clock()
        self.tree.blockSignals(True)
        self.tree.clear()
        folders: dict[PurePosixPath, QTreeWidgetItem] = {}

        def folder(path: PurePosixPath) -> QTreeWidgetItem | None:
            if str(path) in ("", "."):
                return None
            if path not in folders:
                parent = folder(path.parent)
                item = QTreeWidgetItem([path.name, "", "", ""])
                item.setFlags(
                    item.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsAutoTristate
                )
                if parent is None:
                    self.tree.addTopLevelItem(item)
                else:
                    parent.addChild(item)
                folders[path] = item
            return folders[path]

        for file in shown:
            pure = PurePosixPath(file.path)
            parent = folder(pure.parent)
            latest = file.latest
            item = QTreeWidgetItem(
                [
                    pure.name,
                    texts.size(latest.size_bytes) if latest else "",
                    texts.moment(latest.at, now) if latest else "aucune copie utilisable",
                    "présent" if file.on_computer else "supprimé",
                ]
            )
            item.setData(0, PATH_ROLE, str(file.path))
            if latest is not None:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                checked = file.path in self._checked
                item.setCheckState(0, Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            else:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            if parent is None:
                self.tree.addTopLevelItem(item)
            else:
                parent.addChild(item)
        for item in folders.values():
            if item.checkState(0) is Qt.CheckState.PartiallyChecked or query or deleted_only:
                item.setExpanded(True)
        if len(shown) <= 50 or query or deleted_only:
            self.tree.expandAll()
        self.tree.blockSignals(False)
        total = len(self._files)
        if query or deleted_only:
            self.found.setText(f"{len(shown)} sur {texts.plural(total, 'fichier')}")
        else:
            self.found.setText(texts.plural(total, "fichier"))
        self._count()

    def _filter_changed(self, _: object = None) -> None:
        self._fill_tree()

    def _current_changed(
        self, item: QTreeWidgetItem | None, _: QTreeWidgetItem | None = None
    ) -> None:
        self._show_versions(item)

    def _version_changed(self, _: int = 0) -> None:
        self._enable(not self.busy)

    def _item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if column != 0:
            return
        value = item.data(0, PATH_ROLE)
        if not isinstance(value, str):
            return
        path = next((f.path for f in self._files if str(f.path) == value), None)
        if path is None:
            return
        if item.checkState(0) is Qt.CheckState.Checked:
            self._checked.add(path)
        else:
            self._checked.discard(path)
        self._count()

    def _uncheck_all(self) -> None:
        self._checked.clear()
        self._fill_tree()

    def _file_of(self, item: QTreeWidgetItem | None) -> RestorableFile | None:
        if item is None:
            return None
        value = item.data(0, PATH_ROLE)
        return next((f for f in self._files if str(f.path) == value), None)

    def _history(self) -> None:
        """Historique des versions (09 n) of the file shown, from its backup's folder."""
        choice = self.current
        file = self._file_of(self.tree.currentItem())
        if choice is not None and file is not None and self._open_versions is not None:
            self._open_versions(choice.source_root, str(file.path))

    def _show_versions(self, item: QTreeWidgetItem | None) -> None:
        file = self._file_of(item)
        self.history_button.setEnabled(file is not None)
        self.versions.clear()
        if file is None:
            self.versions_title.setText("Versions")
            self.versions_hint.setText("Cliquez sur un fichier pour voir ses versions.")
            self.versions.hide()
        else:
            self.versions_title.setText(f"Versions de {file.name}")
            copies = versions_newest_first(file)
            self.versions_hint.setText(
                "Aucune copie utilisable sur la clé."
                if not copies
                else f"{texts.plural(len(copies), 'version gardée', 'versions gardées')}"
                " sur la clé, la plus récente en premier. Une version est restaurée sous"
                " le nom du fichier."
            )
            now = self._clock()
            for copy in copies:
                row = QListWidgetItem(
                    f"{texts.moment(copy.at, now)}  ·  {texts.size(copy.size_bytes)}"
                    f"  ·  {KIND[copy.kind]}"
                )
                self.versions.addItem(row)
            self.versions.setVisible(bool(copies))
        self._enable(not self.busy)

    # ----- Choices -----------------------------------------------------------------------

    def _count(self) -> None:
        count = len(self._checked)
        self.restore_button.setText(
            f"Restaurer la sélection ({count})" if count else "Restaurer la sélection"
        )
        self._enable(not self.busy)

    def _enable(self, enabled: bool) -> None:
        choice = self.current
        connected = choice is not None and choice.drive_connected
        self.refresh_button.setEnabled(enabled)
        self.backup_box.setEnabled(enabled)
        for widget in (self.by_files, self.by_point, self.point_box):
            widget.setEnabled(enabled)
        self.change_button.setEnabled(enabled and choice is not None)
        self.restore_button.setEnabled(enabled and connected and bool(self._checked))
        self.version_button.setEnabled(enabled and connected and self.versions.currentRow() >= 0)

    def _change_folder(self) -> None:
        start = self._new_folder.parent if self._new_folder is not None else Path.home()
        chosen = self._choose(start)
        if chosen is not None:
            self._new_folder = chosen
            self.new_path.setText(str(chosen))
            self.to_new.setChecked(True)

    def _destination(self) -> Path | None:
        return None if self.to_original.isChecked() else self._new_folder

    def _restore_checked(self) -> None:
        choice = self.current
        if choice is None or not self._checked:
            return
        missing = without_copy(self._files, self._checked)
        if self.point_content is not None:
            missing += list(self.point_content.unavailable)
        self._prepare(choice, requests_for(self._files, self._checked), missing)

    def _restore_version(self) -> None:
        choice = self.current
        file = self._file_of(self.tree.currentItem())
        row = self.versions.currentRow()
        if choice is None or file is None or row < 0:
            return
        copy: RecoveryCopy = versions_newest_first(file)[row]
        self._prepare(choice, [request_for_version(file, copy)], [])

    # ----- Plan, confirm, restore --------------------------------------------------------

    def _prepare(
        self, choice: BackupChoice, requests: Sequence[RestoreRequest], missing: list[str]
    ) -> None:
        destination = self._destination()

        def work() -> object:
            return self._service.prepare(choice.name, requests, destination)

        def planned(result: object) -> None:
            if isinstance(result, Prepared):
                self._ask(choice, result, missing)

        self._start(work, planned)

    def _ask(self, choice: BackupChoice, prepared: Prepared, missing: list[str]) -> None:
        plan, A = prepared.plan, RestoreAction
        blocked = [i for i in plan.items if i.action is A.BLOCKED]
        if not plan.enough_space:
            self._say(
                f"Pas assez de place : {texts.size(plan.space_needed)} nécessaires"
                f" (fichiers, mises à l'abri et réserve), {texts.size(plan.free_bytes)} libres."
                " Rien n'a été restauré.",
                "warning",
            )
            return
        if prepared.to_write == 0:
            reason = "déjà identiques à la destination"
            if blocked:
                reason = f"impossibles à restaurer ({blocked[0].reason})"
            self._say(f"Rien à restaurer : les fichiers choisis sont {reason}.", "warning")
            return
        lines = [f"Depuis la clé « {choice.drive_label} » vers :", str(prepared.destination)]
        if prepared.create_destination:
            lines.append("Ce nouveau dossier sera créé.")
        lines.append("")
        targets = [str(i.request.target) for i in plan.items if i.action in (A.CREATE, A.REPLACE)]
        lines += [f"• {name}" for name in targets[:LISTED]]
        if len(targets) > LISTED:
            lines.append(f"… et {len(targets) - LISTED} autres")
        lines.append("")
        if plan.count(A.CREATE):
            lines.append(f"{texts.plural(plan.count(A.CREATE), 'fichier créé', 'fichiers créés')}")
        if plan.count(A.REPLACE):
            lines.append(
                f"{texts.plural(plan.count(A.REPLACE), 'fichier remplacé', 'fichiers remplacés')}"
                " : la version actuelle est d'abord mise à l'abri (Restore protection)."
            )
        if plan.count(A.IDENTICAL):
            same = texts.plural(
                plan.count(A.IDENTICAL), "fichier déjà identique", "fichiers déjà identiques"
            )
            lines.append(f"{same} : laissé(s) tel(s) quel(s).")
        if blocked or missing:
            impossible = texts.plural(
                len(blocked) + len(missing), "fichier impossible", "fichiers impossibles"
            )
            lines.append(f"{impossible} à restaurer (copie absente ou différente sur la clé).")
        lines.append(
            f"{texts.size(plan.bytes_to_write)} à écrire, {texts.size(plan.free_bytes)} libres."
        )
        if self.point_content is not None:
            lines.append(
                f"Point de restauration {texts.moment(self.point_content.point.at, self._clock())}"
                " : les fichiers ajoutés depuis ne sont pas touchés, rien n'est supprimé."
            )
        lines.append("Chaque copie est vérifiée avant d'être comptée comme restaurée.")
        title = f"Restaurer {texts.plural(prepared.to_write, 'fichier')} ?"
        if not self._confirm(title, "\n".join(lines)):
            return

        def work() -> object:
            return self._service.restore(prepared)

        self._start(work, self._restored)

    def _restored(self, result: object) -> None:
        if not isinstance(result, Restored):
            return
        restored = texts.plural(result.restored, "fichier restauré", "fichiers restaurés")
        text = f"{restored} dans {result.destination}."
        if result.protection_folder is not None:
            text += f" Les fichiers remplacés sont gardés dans {result.protection_folder}."
        if result.problems:
            first = ", ".join(name for name, _ in result.problems[:5])
            failed = texts.plural(
                len(result.problems), "fichier non restauré", "fichiers non restaurés"
            )
            text += f" {failed} : {first}."
        self._checked.clear()
        self.by_files.setChecked(True)  # back to the files (and their versions now)
        self._backup_changed()
        self._done_folder = result.destination
        self._say(text, "good" if result.done else "warning")
        self.open_button.show()

    def _open_done(self) -> None:
        if self._done_folder is not None:
            self._open(self._done_folder)

    # ----- Running ----------------------------------------------------------------------

    def _say(self, text: str, style: str) -> None:
        self.status.setText(text)
        self.status.setObjectName(style)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.show()
        self.open_button.hide()

    def _start(self, work: Callable[[], object], then: Callable[[object], None]) -> None:
        self.busy = True
        self._enable(False)
        self.tree.setEnabled(False)
        self._say("En cours… Ne débranchez pas la clé.", "muted")

        def done(result: object) -> None:
            self.busy = False
            self.tree.setEnabled(True)
            self._enable(True)
            if isinstance(result, SyncForgeError):
                self._say(f"Rien n'a été restauré : {result.message}", "warning")
                return
            if isinstance(result, Exception):
                self._say(f"Erreur inattendue : {result}", "warning")
                return
            self.status.hide()
            then(result)

        self._run(work, done)
