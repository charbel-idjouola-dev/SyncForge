"""Settings page and the pages still to come."""

from collections.abc import Callable

from PySide6.QtWidgets import QButtonGroup, QRadioButton, QVBoxLayout, QWidget

from syncforge.interfaces.desktop.theme import ThemeChoice
from syncforge.interfaces.desktop.widgets import card, label

THEME_LABELS = {
    ThemeChoice.AUTO: "Automatique : suivre Windows",
    ThemeChoice.LIGHT: "Clair (mode jour)",
    ThemeChoice.DARK: "Sombre (mode nuit)",
}


def _page(title: str) -> tuple[QWidget, QVBoxLayout]:
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(36, 28, 36, 28)
    layout.setSpacing(18)
    layout.addWidget(label(title, "title"))
    return page, layout


def coming_page(title: str, what: str) -> QWidget:
    page, layout = _page(title)
    layout.addWidget(card(label("Bientôt", "section"), label(what, "muted", wrap=True)))
    layout.addStretch(1)
    return page


class SettingsPage(QWidget):
    def __init__(self, current: ThemeChoice, on_theme: Callable[[ThemeChoice], None]) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 28, 36, 28)
        layout.setSpacing(18)
        layout.addWidget(label("Réglages", "title"))
        self.buttons: dict[ThemeChoice, QRadioButton] = {}
        group = QButtonGroup(self)
        rows: list[QWidget] = []
        for choice, text in THEME_LABELS.items():
            button = QRadioButton(text)
            button.setChecked(choice is current)
            button.toggled.connect(self._chooser(choice, on_theme))
            group.addButton(button)
            self.buttons[choice] = button
            rows.append(button)
        hint = label("Votre choix est gardé pour les prochains lancements.", "muted", wrap=True)
        layout.addWidget(card(label("Apparence", "section"), *rows, hint))
        layout.addStretch(1)

    @staticmethod
    def _chooser(
        choice: ThemeChoice, on_theme: Callable[[ThemeChoice], None]
    ) -> Callable[[bool], None]:
        def chosen(checked: bool) -> None:
            if checked:
                on_theme(choice)

        return chosen
