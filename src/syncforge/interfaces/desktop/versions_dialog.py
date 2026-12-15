"""Historique des versions of one file (UI-18, D09.4, D09-h).

Every version SyncForge keeps of the file, most recent first, and what can be done
with one: open a copy, export it, show where it is on the drive, protect it (or no
longer), compare two. Nothing is ever written on the drive from here.
"""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QPlainTextEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from syncforge.application.errors import SyncForgeError
from syncforge.application.versions import FileHistory, VersionLine
from syncforge.infrastructure.versions import Versions
from syncforge.interfaces.desktop import texts
from syncforge.interfaces.desktop.decisions_page import Confirm, ask
from syncforge.interfaces.desktop.widgets import label

type Chooser = Callable[[Path], Path | None]


def show(path: Path) -> None:
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def choose_export(suggested: Path) -> Path | None:
    chosen, _ = QFileDialog.getSaveFileName(None, "Exporter la version", str(suggested))
    return Path(chosen) if chosen else None


def _button(text: str, name: str = "secondary") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    return button


class VersionsDialog(QDialog):
    def __init__(
        self,
        service: Versions,
        source: str,
        path: str,
        clock: Callable[[], datetime],
        *,
        opener: Callable[[Path], object] = show,
        chooser: Chooser = choose_export,
        confirm: Confirm = ask,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._source = source
        self._path = path
        self._clock = clock
        self._open = opener
        self._choose = chooser
        self._confirm = confirm
        self.history = FileHistory(source, path, ())
        self.setWindowTitle(f"Historique des versions — {Path(path).name}")
        self.resize(900, 640)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)
        layout.addWidget(label("Historique des versions", "title"))
        layout.addWidget(label(f"{path} — dans {source}", "muted", wrap=True))
        layout.addWidget(
            label(
                "Rien n'est modifié sur le support depuis cette fenêtre. Une version protégée"
                " n'est jamais supprimée par le nettoyage. Pour comparer, choisissez deux"
                " versions (Ctrl + clic).",
                "muted",
                wrap=True,
            )
        )
        self.tree = QTreeWidget()
        self.tree.setColumnCount(6)
        self.tree.setHeaderLabels(["Date", "Version", "Taille", "Support", "État", "Protégée"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        header = self.tree.header()
        for column in range(6):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.tree.itemSelectionChanged.connect(self._selected)
        layout.addWidget(self.tree, 2)
        self.detail = label("", "muted", wrap=True)
        layout.addWidget(self.detail)
        self.message = label("", wrap=True)
        self.message.hide()
        layout.addWidget(self.message)

        actions = QHBoxLayout()
        self.open_button = _button("Ouvrir une copie")
        self.open_button.clicked.connect(self._open_copy)
        self.export_button = _button("Exporter…")
        self.export_button.clicked.connect(self._export)
        self.location_button = _button("Voir l'emplacement")
        self.location_button.clicked.connect(self._location)
        self.protect_button = _button("Protéger")
        self.protect_button.clicked.connect(self._protect)
        self.compare_button = _button("Comparer les deux", "primary")
        self.compare_button.clicked.connect(self._compare)
        for button in (
            self.open_button,
            self.export_button,
            self.location_button,
            self.protect_button,
        ):
            actions.addWidget(button)
        actions.addStretch(1)
        actions.addWidget(self.compare_button)
        layout.addLayout(actions)
        self.comparison = QPlainTextEdit()
        self.comparison.setReadOnly(True)
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        self.comparison.setFont(mono)
        self.comparison.hide()
        layout.addWidget(self.comparison, 2)
        close = QHBoxLayout()
        close.addStretch(1)
        self.close_button = _button("Fermer")
        self.close_button.clicked.connect(self.accept)
        close.addWidget(self.close_button)
        layout.addLayout(close)
        self.refresh()

    # ----- Reading ------------------------------------------------------------------

    def refresh(self) -> None:
        keep = {v.key for v in self.selected}
        try:
            self.history = self._service.history(self._source, self._path)
        except SyncForgeError as error:
            self.history = FileHistory(self._source, self._path, ())
            self._say(f"Lecture impossible : {error.message}")
        now = self._clock()
        self.tree.blockSignals(True)
        self.tree.clear()
        for version in self.history.versions:
            item = QTreeWidgetItem(
                [
                    texts.moment(version.saved_at, now),
                    texts.version_kind(version),
                    texts.size(version.size_bytes),
                    f"« {version.drive_label} » · {texts.POLICY[version.policy]}",
                    texts.version_state(version, now),
                    "Oui" if version.protected else "",
                ]
            )
            self.tree.addTopLevelItem(item)
            item.setSelected(version.key in keep)
        self.tree.blockSignals(False)
        if not self.selected and self.history.versions:
            first = self.tree.topLevelItem(0)
            if first is not None:
                first.setSelected(True)
        self._selected()

    @property
    def selected(self) -> list[VersionLine]:
        rows = sorted(self.tree.indexOfTopLevelItem(i) for i in self.tree.selectedItems())
        return [self.history.versions[r] for r in rows if 0 <= r < len(self.history.versions)]

    def _selected(self) -> None:
        chosen = self.selected
        one = chosen[0] if len(chosen) == 1 else None
        for button in (self.open_button, self.export_button, self.location_button):
            button.setEnabled(one is not None and one.readable)
        self.protect_button.setEnabled(one is not None and one.can_protect)
        self.protect_button.setText(
            "Ne plus protéger" if one is not None and one.protected else "Protéger"
        )
        self.compare_button.setEnabled(len(chosen) == 2 and all(v.readable for v in chosen))
        if one is None:
            self.detail.setText(
                "Deux versions choisies." if len(chosen) == 2 else "Choisissez une version."
            )
            return
        text = (
            f"{texts.POLICY[one.policy]} « {one.protection} » — sur le support :"
            f" {one.path_on_drive}\nEmpreinte : {one.sha256}"
        )
        if not one.can_protect:
            text += "\nLes copies d'une synchronisation dans les deux sens ne se protègent pas."
        self.detail.setText(text)

    # ----- Acting -------------------------------------------------------------------

    def _one(self) -> VersionLine | None:
        chosen = self.selected
        return chosen[0] if len(chosen) == 1 else None

    def _open_copy(self) -> None:
        version = self._one()
        if version is None:
            return
        try:
            opened = self._service.open_copy(version, Path(self._path).name)
        except SyncForgeError as error:
            self._say(error.message)
            return
        self._say(f"Copie ouverte : {opened}. La version sur le support n'est pas touchée.")
        self._open(opened)

    def _export(self) -> None:
        version = self._one()
        if version is None:
            return
        name = Path(self._path)
        moment = version.saved_at.astimezone().strftime("%Y-%m-%d %Hh%M")
        suggested = Path.home() / f"{name.stem} (version du {moment}){name.suffix}"
        target = self._choose(suggested)
        if target is None:
            return
        try:
            saved = self._service.export(version, target)
        except SyncForgeError as error:
            self._say(error.message)
            return
        self._say(f"Version enregistrée : {saved}.")

    def _location(self) -> None:
        version = self._one()
        if version is None:
            return
        try:
            folder = self._service.location(version)
        except SyncForgeError as error:
            self._say(error.message)
            return
        self._open(folder)

    def _protect(self) -> None:
        version = self._one()
        if version is None:
            return
        protect = not version.protected
        if not protect and not self._confirm(
            "Ne plus protéger cette version ?",
            "Elle pourra alors être supprimée par un nettoyage, si les règles de"
            " conservation le permettent.",
        ):
            return
        try:
            self._service.set_protected(version, protect)
        except SyncForgeError as error:
            self._say(error.message)
            return
        self._say(
            "Version protégée : le nettoyage ne la supprimera jamais."
            if protect
            else "Cette version n'est plus protégée."
        )
        self.refresh()

    def _compare(self) -> None:
        chosen = self.selected
        if len(chosen) != 2:
            return
        try:
            result = self._service.compare(chosen[0], chosen[1])
        except SyncForgeError as error:
            self._say(error.message)
            return
        self.comparison.setPlainText(texts.comparison_text(result, self._clock()))
        self.comparison.show()

    def _say(self, text: str) -> None:
        self.message.setText(text)
        self.message.show()
