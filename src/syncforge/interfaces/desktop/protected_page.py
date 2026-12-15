"""Données protégées page: where the copies of each file are (UI-10, 11, 12; D09-g).

The followed folders, with how many of their files are in each category; a folder's
files, most at risk first; a file's copies. Read only: nothing is changed from this
page; "Restaurer…" and "Sauvegarder maintenant" lead to the pages that act.
"""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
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
from syncforge.application.protected import (
    LEVELS_IN_ORDER,
    FileProtection,
    FolderProtection,
    Level,
)
from syncforge.infrastructure.protected_data import ProtectedData
from syncforge.interfaces.desktop import texts
from syncforge.interfaces.desktop.widgets import card, label

SHOWN_AT_MOST = 2000
"""Files listed at once; the rest is counted (filter by category to see them)."""
COUNT_COLUMNS = (Level.SEVERAL, Level.SINGLE, Level.OLDER, Level.NEVER, Level.DAMAGED)


def _button(text: str, name: str = "secondary") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    return button


def _row(tree: QTreeWidget) -> int:
    item = tree.currentItem()
    return -1 if item is None else tree.indexOfTopLevelItem(item)


def _choose(tree: QTreeWidget, index: int) -> None:
    item = tree.topLevelItem(index) if index >= 0 else None
    if item is not None:
        tree.setCurrentItem(item)


class ProtectedPage(QScrollArea):
    def __init__(
        self,
        service: ProtectedData,
        clock: Callable[[], datetime],
        *,
        go_restore: Callable[[], object] | None = None,
        copy_now: Callable[[list[str]], object] | None = None,
        open_versions: Callable[[str, str], object] | None = None,
    ) -> None:
        super().__init__()
        self._service = service
        self._clock = clock
        self._go_restore = go_restore
        self._copy_now = copy_now
        self._open_versions = open_versions
        self.folders: tuple[FolderProtection, ...] = ()
        self.shown_files: list[FileProtection] = []
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        self.setWidget(body)
        outer = QVBoxLayout(body)
        outer.setContentsMargins(36, 28, 36, 28)
        outer.setSpacing(16)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.addWidget(label("Données protégées", "title"))
        titles.addWidget(
            label(
                "Où sont les copies de vos fichiers. Seuls comptent les supports différents :"
                " deux copies sur la même clé sont perdues ensemble.",
                "muted",
                wrap=True,
            )
        )
        header.addLayout(titles, 1)
        self.refresh_button = _button("Actualiser")
        self.refresh_button.clicked.connect(self.refresh)
        header.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignBottom)
        outer.addLayout(header)
        self.status = label("", "muted", wrap=True)
        self.status.hide()
        outer.addWidget(self.status)

        # The followed folders (UI-10)
        self.folder_tree = QTreeWidget()
        self.folder_tree.setColumnCount(len(COUNT_COLUMNS) + 2)
        self.folder_tree.setHeaderLabels(
            ["Dossier", *(texts.LEVEL[level] for level in COUNT_COLUMNS), "Exclus"]
        )
        self.folder_tree.setRootIsDecorated(False)
        self.folder_tree.setMinimumHeight(110)
        self.folder_tree.setMaximumHeight(200)
        folder_header = self.folder_tree.header()
        folder_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, len(COUNT_COLUMNS) + 2):
            folder_header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.folder_tree.currentItemChanged.connect(self._folder_chosen)
        self.empty_note = label(
            "Aucun dossier n'est encore suivi : protégez-en un depuis l'Accueil.", "muted"
        )
        outer.addWidget(card(label("Vos dossiers", "section"), self.folder_tree, self.empty_note))

        # One folder (UI-11)
        self.folder_title = label("Choisissez un dossier", "section")
        self.folder_line = label("", "muted", wrap=True)
        self.level_box = QComboBox()
        self.level_box.addItem("Tous les fichiers")
        for level in LEVELS_IN_ORDER:
            self.level_box.addItem(texts.LEVEL[level])
        self.level_box.currentIndexChanged.connect(self._show_files)
        filters = QHBoxLayout()
        filters.addWidget(self.level_box)
        filters.addStretch(1)
        self.copy_button = _button("Sauvegarder maintenant", "primary")
        self.copy_button.clicked.connect(self._copy)
        self.copy_button.setEnabled(False)
        if copy_now is None:
            self.copy_button.hide()
        filters.addWidget(self.copy_button)
        self.file_tree = QTreeWidget()
        self.file_tree.setColumnCount(4)
        self.file_tree.setHeaderLabels(["Fichier", "Protection", "Copies", "Taille"])
        self.file_tree.setRootIsDecorated(False)
        self.file_tree.setUniformRowHeights(True)
        self.file_tree.setMinimumHeight(260)
        file_header = self.file_tree.header()
        file_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3):
            file_header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.file_tree.currentItemChanged.connect(self._file_chosen)
        self.more_note = label("", "muted", wrap=True)
        self.more_note.hide()
        outer.addWidget(
            card(self.folder_title, self.folder_line, filters, self.file_tree, self.more_note)
        )

        # One file (UI-12)
        self.file_title = label("Choisissez un fichier", "section")
        self.file_meaning = label("", "muted", wrap=True)
        self.copies = QListWidget()
        self.copies.setMinimumHeight(90)
        restore_row = QHBoxLayout()
        restore_row.addWidget(
            label("Pour remettre une version d'un fichier : page Restaurer.", "muted"), 1
        )
        self.restore_button = _button("Restaurer…")
        if go_restore is not None:
            self.restore_button.clicked.connect(go_restore)
        else:
            self.restore_button.hide()
        restore_row.addWidget(self.restore_button)
        self.history_button = _button("Historique des versions…", "primary")
        self.history_button.clicked.connect(self._history)
        self.history_button.setEnabled(False)
        if open_versions is None:
            self.history_button.hide()
        restore_row.addWidget(self.history_button)
        outer.addWidget(card(self.file_title, self.file_meaning, self.copies, restore_row))
        outer.addStretch(1)

    # ----- Reading ------------------------------------------------------------------

    def refresh(self, _: object = None) -> None:
        keep = self.current_folder.source if self.current_folder else None
        try:
            self.folders = self._service.folders()
        except SyncForgeError as error:
            self.folders = ()
            self._say(f"Lecture impossible : {error.message}")
        else:
            self.status.hide()
        self.folder_tree.blockSignals(True)
        self.folder_tree.clear()
        for folder in self.folders:
            name = Path(folder.source).name or folder.source
            if folder.missing:
                row = [f"{name} — introuvable sur l'ordinateur", *("—" for _ in COUNT_COLUMNS), ""]
            else:
                row = [
                    name,
                    *(texts.number(folder.count(level)) for level in COUNT_COLUMNS),
                    texts.number(folder.excluded),
                ]
            item = QTreeWidgetItem(row)
            item.setToolTip(0, folder.source)
            for column in range(1, len(row)):
                item.setTextAlignment(column, Qt.AlignmentFlag.AlignCenter)
            self.folder_tree.addTopLevelItem(item)
        self.folder_tree.blockSignals(False)
        self.empty_note.setVisible(not self.folders)
        self.folder_tree.setVisible(bool(self.folders))
        sources = [f.source for f in self.folders]
        index = sources.index(keep) if keep in sources else (0 if sources else -1)
        _choose(self.folder_tree, index)
        self._folder_chosen()

    @property
    def current_folder(self) -> FolderProtection | None:
        index = _row(self.folder_tree)
        return self.folders[index] if 0 <= index < len(self.folders) else None

    @property
    def level_filter(self) -> Level | None:
        index = self.level_box.currentIndex()
        return LEVELS_IN_ORDER[index - 1] if index > 0 else None

    def _folder_chosen(self, *_: object) -> None:
        folder = self.current_folder
        if folder is None:
            self.folder_title.setText("Choisissez un dossier")
            self.folder_line.setText("")
            self.copy_button.setEnabled(False)
        else:
            self.folder_title.setText(Path(folder.source).name or folder.source)
            line = f"{folder.source} — {texts.protections_line(folder)}"
            if folder.missing:
                line += "\nCe dossier n'est plus sur l'ordinateur : rien à comparer."
            elif folder.excluded:
                line += (
                    f"\n{texts.plural(folder.excluded, 'fichier exclu', 'fichiers exclus')}"
                    " par vos règles (jamais copiés, comptés à part)."
                )
            self.folder_line.setText(line)
            self.copy_button.setEnabled(bool(self._names_to_copy(folder)))
        self._show_files()

    def _show_files(self, _: object = None) -> None:
        folder = self.current_folder
        wanted = self.level_filter
        files = [] if folder is None else [f for f in folder.files if wanted in (None, f.level)]
        self.shown_files = files[:SHOWN_AT_MOST]
        self.file_tree.blockSignals(True)
        self.file_tree.clear()
        for file in self.shown_files:
            item = QTreeWidgetItem(
                [
                    file.path,
                    texts.LEVEL[file.level],
                    texts.drives_count(file),
                    texts.size(file.size_bytes),
                ]
            )
            self.file_tree.addTopLevelItem(item)
        self.file_tree.blockSignals(False)
        hidden = len(files) - len(self.shown_files)
        self.more_note.setText(
            f"Et {texts.plural(hidden, 'autre fichier')} : choisissez une catégorie pour les voir."
        )
        self.more_note.setVisible(hidden > 0)
        _choose(self.file_tree, 0)
        self._file_chosen()

    def _file_chosen(self, *_: object) -> None:
        index = _row(self.file_tree)
        file = self.shown_files[index] if 0 <= index < len(self.shown_files) else None
        self.copies.clear()
        self.history_button.setEnabled(file is not None and bool(file.copies))
        if file is None:
            self.file_title.setText("Choisissez un fichier")
            self.file_meaning.setText("")
            return
        self.file_title.setText(f"{file.path} — {texts.LEVEL[file.level]}")
        now = self._clock()
        modified = (
            "" if file.modified_at is None else f", modifié {texts.moment(file.modified_at, now)}"
        )
        self.file_meaning.setText(
            f"{texts.size(file.size_bytes)}{modified}.\n{texts.LEVEL_MEANING[file.level]}"
        )
        for copy in file.copies:
            text = texts.copy_line(copy, now)
            if copy.path_on_drive:
                text += f"\n    {copy.path_on_drive}"
            self.copies.addItem(text)
        if not file.copies:
            self.copies.addItem("Aucune copie.")

    # ----- Acting elsewhere -----------------------------------------------------------

    @staticmethod
    def _names_to_copy(folder: FolderProtection) -> list[str]:
        return [p.name for p in folder.protections if not p.stopped]

    def _copy(self) -> None:
        folder = self.current_folder
        if folder is not None and self._copy_now is not None:
            self._copy_now(self._names_to_copy(folder))

    @property
    def current_file(self) -> FileProtection | None:
        index = _row(self.file_tree)
        return self.shown_files[index] if 0 <= index < len(self.shown_files) else None

    def _history(self) -> None:
        folder, file = self.current_folder, self.current_file
        if folder is not None and file is not None and self._open_versions is not None:
            self._open_versions(folder.source, file.path)

    def _say(self, text: str) -> None:
        self.status.setText(text)
        self.status.show()
