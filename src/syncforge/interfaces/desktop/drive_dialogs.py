"""Two windows opened from a drive's card (milestone 09 j, D09-d).

- "Nettoyer…": the old versions the retention rules allow to delete, all listed; the
  owner confirms, "Annuler" is the default. Current and protected versions are never
  in the list (D03-b, D03-c).
- "Renommer…": the name SyncForge shows; nothing is written on the drive.
"""

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from syncforge.application.drives import NAME_MAX, CleanupPreview
from syncforge.application.errors import SyncForgeError
from syncforge.interfaces.desktop import texts
from syncforge.interfaces.desktop.widgets import label


def _button(text: str, name: str = "secondary") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    return button


class CleanupDialog(QDialog):
    def __init__(
        self,
        preview: CleanupPreview,
        confirm: Callable[[CleanupPreview], object],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Nettoyer « {preview.label} »")
        self.resize(720, 520)
        self.preview = preview
        count = len(preview.lines)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)
        layout.addWidget(label(f"Nettoyer « {preview.label} »", "title"))
        self.summary = label(
            f"Les règles de conservation permettent de supprimer "
            f"{texts.plural(count, 'ancienne version', 'anciennes versions')}"
            f" ({texts.size(preview.freed_bytes)}). Place libre aujourd'hui :"
            f" {texts.size(preview.free_bytes)}.",
            wrap=True,
        )
        layout.addWidget(self.summary)
        layout.addWidget(
            label(
                "Les versions actuelles et les versions protégées ne sont jamais supprimées."
                " Les règles sont revues juste avant : une version qu'elles gardent"
                " désormais n'est pas supprimée. Une version supprimée ne peut plus être"
                " restaurée.",
                "muted",
                wrap=True,
            )
        )
        self.version_list = QListWidget()
        self.version_list.setWordWrap(True)
        self.version_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for line in preview.lines:
            local = line.backed_up_at.astimezone()
            item = QListWidgetItem(
                f"{local:%d/%m/%Y %H:%M} · {texts.size(line.size_bytes)} · {line.path}"
            )
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.version_list.addItem(item)
        if not count:
            item = QListWidgetItem("Rien à nettoyer : les règles gardent toutes les versions.")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.version_list.addItem(item)
        layout.addWidget(self.version_list, 1)
        buttons = QHBoxLayout()
        self.cancel_button = _button("Annuler")
        self.cancel_button.clicked.connect(self.reject)
        self.delete_button = _button(
            f"Supprimer {texts.plural(count, 'ancienne version', 'anciennes versions')}",
            "primary",
        )
        self.delete_button.setEnabled(bool(count))

        def go() -> None:
            self.accept()
            confirm(preview)

        self.delete_button.clicked.connect(go)
        buttons.addWidget(self.cancel_button)
        buttons.addStretch(1)
        buttons.addWidget(self.delete_button)
        layout.addLayout(buttons)
        self.cancel_button.setDefault(True)
        self.cancel_button.setFocus()


class RenameDialog(QDialog):
    def __init__(
        self,
        current: str,
        rename: Callable[[str], str],
        on_done: Callable[[str], object],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Renommer « {current} »")
        self.resize(520, 240)
        self._rename = rename
        self._on_done = on_done
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)
        layout.addWidget(label(f"Renommer « {current} »", "title"))
        layout.addWidget(
            label(
                "Le nom que SyncForge affiche pour ce support. Rien n'est écrit sur le"
                " support : son nom dans Windows et son identité ne changent pas.",
                "muted",
                wrap=True,
            )
        )
        self.field = QLineEdit(current)
        self.field.setMaxLength(NAME_MAX + 20)  # a longer name is refused with its reason
        self.field.selectAll()
        self.field.returnPressed.connect(self.apply)
        layout.addWidget(self.field)
        self.message = label("", "warning", wrap=True)
        self.message.hide()
        layout.addWidget(self.message)
        layout.addStretch(1)
        buttons = QHBoxLayout()
        self.cancel_button = _button("Annuler")
        self.cancel_button.clicked.connect(self.reject)
        self.rename_button = _button("Renommer", "primary")
        self.rename_button.clicked.connect(self.apply)
        buttons.addWidget(self.cancel_button)
        buttons.addStretch(1)
        buttons.addWidget(self.rename_button)
        layout.addLayout(buttons)

    def apply(self) -> None:
        try:
            name = self._rename(self.field.text())
        except SyncForgeError as error:
            self.message.setText(error.message)
            self.message.show()
            return
        self.accept()
        self._on_done(name)
