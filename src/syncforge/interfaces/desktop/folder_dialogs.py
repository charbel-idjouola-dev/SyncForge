"""Two windows opened from a folder's card (milestone 09 i).

- "Voir avant" (UI-15): what a copy would do now, computed without writing; "Lancer la
  copie" starts it, "Fermer" changes nothing.
- "Exclusions" (UI-05): the rules of a backup or a mirror. A change counts from the
  next copy; nothing is copied or deleted when it is made.
"""

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from syncforge.application.errors import SyncForgeError
from syncforge.application.exclusions import SUGGESTIONS, describe
from syncforge.application.protections import RunPlan
from syncforge.infrastructure.protections import Protections
from syncforge.interfaces.desktop import texts
from syncforge.interfaces.desktop.widgets import label


def _button(text: str, name: str = "secondary") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    return button


def choose_subfolder(start: Path) -> Path | None:
    chosen = QFileDialog.getExistingDirectory(None, "Sous-dossier à exclure", str(start))
    return Path(chosen) if chosen else None


class PlanDialog(QDialog):
    def __init__(
        self, plan: RunPlan, launch: Callable[[str], object], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Ce qui va changer")
        self.resize(640, 420)
        self.plan = plan
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)
        layout.addWidget(label(f"« {plan.name} » : ce qui va changer", "title"))
        self.lines = [label(line, wrap=True) for line in texts.plan_text(plan)]
        for line in self.lines:
            line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(line)
        if not plan.enough_space:
            self.lines[-2 if not plan.unreadable else -3].setObjectName("warning")
        layout.addStretch(1)
        buttons = QHBoxLayout()
        self.close_button = _button("Fermer")
        self.close_button.clicked.connect(self.reject)
        self.launch_button = _button("Lancer la copie", "primary")
        self.launch_button.setEnabled(plan.enough_space)
        if not plan.enough_space:
            self.launch_button.setToolTip("Pas assez de place sur la clé")

        def go() -> None:
            self.accept()
            launch(plan.name)

        self.launch_button.clicked.connect(go)
        buttons.addWidget(self.close_button)
        buttons.addStretch(1)
        buttons.addWidget(self.launch_button)
        layout.addLayout(buttons)
        self.close_button.setDefault(True)


class RulesDialog(QDialog):
    def __init__(
        self,
        service: Protections,
        name: str,
        source: Path,
        *,
        chooser: Callable[[Path], Path | None] = choose_subfolder,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Exclusions de « {name} »")
        self.resize(700, 680)
        self._service = service
        self._name = name
        self._source = source
        self._chooser = chooser
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)
        layout.addWidget(label(f"Exclusions de « {name} »", "title"))
        layout.addWidget(label(texts.RULES_EXPLANATION, "muted", wrap=True))

        self.rule_list = QListWidget()
        self.rule_list.setMinimumHeight(150)
        self.rule_list.setWordWrap(True)
        self.rule_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.rule_list, 1)
        self.remove_button = _button("Retirer l'exclusion choisie")
        self.remove_button.clicked.connect(self.remove_selected)
        self.rule_list.itemSelectionChanged.connect(self._enable)
        layout.addWidget(self.remove_button, 0, Qt.AlignmentFlag.AlignLeft)

        entry = QHBoxLayout()
        self.field = QLineEdit()
        self.field.setPlaceholderText("*.tmp, node_modules ou Brouillons/Anciens")
        self.field.returnPressed.connect(self.add_typed)
        self.add_button = _button("Ajouter", "primary")
        self.add_button.clicked.connect(self.add_typed)
        self.folder_button = _button("Choisir un sous-dossier…")
        self.folder_button.clicked.connect(self.add_folder)
        entry.addWidget(self.field, 1)
        entry.addWidget(self.add_button)
        entry.addWidget(self.folder_button)
        layout.addLayout(entry)

        layout.addWidget(label("Suggestions", "section"))
        self.suggestion_buttons: dict[str, QPushButton] = {}
        for title, rules in SUGGESTIONS.items():
            button = _button(f"{title} : {', '.join(rules)}")
            button.clicked.connect(self._suggestion(rules))
            self.suggestion_buttons[title] = button
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)

        self.message = label("", wrap=True)
        layout.addWidget(self.message)
        close = _button("Fermer")
        close.clicked.connect(self.accept)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        self.refresh()

    def _suggestion(self, rules: tuple[str, ...]) -> Callable[[], None]:
        return lambda: self._add_all(rules)

    def rules(self) -> list[str]:
        found = (
            self.rule_list.item(row).data(Qt.ItemDataRole.UserRole)
            for row in range(self.rule_list.count())
        )
        return [str(rule) for rule in found if rule is not None]

    def refresh(self) -> None:
        self.rule_list.clear()
        for rule in self._service.rules(self._name):
            item = QListWidgetItem(f"{rule} — {describe(rule)}")
            item.setData(Qt.ItemDataRole.UserRole, rule)
            self.rule_list.addItem(item)
        if not self.rule_list.count():
            empty = QListWidgetItem("Aucune exclusion : tout le dossier est copié.")
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.rule_list.addItem(empty)
        self._enable()

    def _enable(self) -> None:
        chosen = self.rule_list.selectedItems()
        self.remove_button.setEnabled(
            bool(chosen) and chosen[0].data(Qt.ItemDataRole.UserRole) is not None
        )

    def _say(self, text: str, style: str) -> None:
        self.message.setText(text)
        self.message.setObjectName(style)
        self.message.style().unpolish(self.message)
        self.message.style().polish(self.message)

    def _add_all(self, rules: tuple[str, ...]) -> None:
        added: list[str] = []
        for text in rules:
            try:
                added.append(self._service.add_rule(self._name, text))
            except SyncForgeError as error:
                self._say(error.message, "warning")
                self.refresh()
                return
        self.refresh()
        self._say(f"Ajouté : {', '.join(added)}. Compte à partir de la prochaine copie.", "good")

    def add_typed(self) -> None:
        self._add_all((self.field.text(),))
        if self.message.objectName() == "good":
            self.field.clear()

    def add_folder(self) -> None:
        chosen = self._chooser(self._source)
        if chosen is None:
            return
        try:
            inside = chosen.resolve().relative_to(self._source.resolve())
        except ValueError:
            self._say("Choisissez un sous-dossier du dossier protégé.", "warning")
            return
        if not inside.parts:
            self._say("C'est le dossier protégé lui-même : il ne peut pas être exclu.", "warning")
            return
        self._add_all(("/".join(inside.parts),))

    def remove_selected(self) -> None:
        chosen = self.rule_list.selectedItems()
        if not chosen:
            return
        rule = chosen[0].data(Qt.ItemDataRole.UserRole)
        if rule is None:
            return
        self._service.remove_rule(self._name, str(rule))
        self.refresh()
        self._say(f"Retiré : {rule}. Compte à partir de la prochaine copie.", "good")
