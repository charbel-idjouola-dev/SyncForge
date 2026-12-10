"""Settings page and the pages still to come."""

from collections.abc import Callable

from PySide6.QtWidgets import QButtonGroup, QPushButton, QRadioButton, QVBoxLayout, QWidget

from syncforge.interfaces.desktop.theme import ThemeChoice
from syncforge.interfaces.desktop.widgets import card, label

THEME_LABELS = {
    ThemeChoice.AUTO: "Automatique : suivre Windows",
    ThemeChoice.LIGHT: "Clair (mode jour)",
    ThemeChoice.DARK: "Sombre (mode nuit)",
}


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
        self.test_notification_button = QPushButton("Essayer une notification")
        self.test_notification_button.setObjectName("secondary")
        self.notification_hint = label(
            "SyncForge prévient par une notification Windows quand une copie faite fenêtre"
            " cachée demande votre attention. Si l'essai n'affiche rien : Paramètres Windows"
            " > Système > Notifications, vérifiez que les notifications sont activées, que"
            " « Ne pas déranger » est désactivé et que « Python » est autorisé.",
            "muted",
            wrap=True,
        )
        self.notifications = card(
            label("Notifications", "section"),
            self.notification_hint,
            self.test_notification_button,
        )
        self.notifications.hide()  # shown once the icon near the clock exists (09 h)
        layout.addWidget(self.notifications)
        layout.addStretch(1)

    def offer_notification_test(self, test: Callable[[], object]) -> None:
        self.test_notification_button.clicked.connect(test)
        self.notifications.show()

    @staticmethod
    def _chooser(
        choice: ThemeChoice, on_theme: Callable[[ThemeChoice], None]
    ) -> Callable[[bool], None]:
        def chosen(checked: bool) -> None:
            if checked:
                on_theme(choice)

        return chosen
