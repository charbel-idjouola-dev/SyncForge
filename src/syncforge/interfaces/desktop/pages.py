"""Settings page (UI-27): appearance, notifications, and since 09 k the general settings.

Automatic copies (the Task Scheduler, D09-e), the frequency of each folder, the
retention rules for every drive and the start with Windows (D09-f). Each change is
made at once and said; switching the automatic copies on or off is confirmed first.
"""

from collections.abc import Callable, Sequence
from datetime import timedelta

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from syncforge.application.automation import (
    DAILY_CHOICES,
    FREQUENCY_CHOICES,
    KEEP_ALL_CHOICES,
    WEEKLY_CHOICES,
    AutomationView,
    retention_policy,
)
from syncforge.application.errors import SyncForgeError
from syncforge.infrastructure.automation import Automation
from syncforge.interfaces.desktop import texts
from syncforge.interfaces.desktop.decisions_page import ask
from syncforge.interfaces.desktop.theme import ThemeChoice
from syncforge.interfaces.desktop.widgets import card, clear, label

THEME_LABELS = {
    ThemeChoice.AUTO: "Automatique : suivre Windows",
    ThemeChoice.LIGHT: "Clair (mode jour)",
    ThemeChoice.DARK: "Sombre (mode nuit)",
}


def _choices(
    box: QComboBox, choices: Sequence[tuple[str, timedelta | None]], current: timedelta | None
) -> None:
    """Fill a list; a value set elsewhere (the lab) stays shown, first."""
    items = list(choices)
    if all(value != current for _, value in items) and current is not None:
        items.insert(0, (texts.period(current).capitalize(), current))
    for text, value in items:
        box.addItem(text, value)
    box.setCurrentIndex(next(i for i, (_, value) in enumerate(items) if value == current))


class SettingsPage(QScrollArea):
    def __init__(
        self,
        current: ThemeChoice,
        on_theme: Callable[[ThemeChoice], None],
        automation: Automation | None = None,
        *,
        confirm: Callable[[str, str], bool] = ask,
    ) -> None:
        super().__init__()
        self._automation = automation
        self._confirm = confirm
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        self.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(36, 28, 36, 28)
        layout.setSpacing(18)
        layout.addWidget(label("Réglages", "title"))
        self.message = label("", wrap=True)
        self.message.hide()
        layout.addWidget(self.message)

        self.automatic_text = label("", wrap=True)
        self.automatic_button = QPushButton("")
        self.automatic_button.clicked.connect(self.toggle_automatic)
        button_row = QHBoxLayout()
        button_row.addWidget(self.automatic_button)
        button_row.addStretch(1)
        self.automatic = card(
            label("Copies automatiques", "section"), self.automatic_text, button_row
        )
        layout.addWidget(self.automatic)
        self.frequencies = QGridLayout()
        self.frequencies.setHorizontalSpacing(16)
        self.frequencies.setVerticalSpacing(8)
        self.frequency_hint = label("", "muted", wrap=True)
        self.frequency_boxes: dict[str, QComboBox] = {}
        self.folders_card = card(
            label("Fréquence de chaque dossier", "section"),
            self.frequency_hint,
            self.frequencies,
        )
        layout.addWidget(self.folders_card)

        self.keep_all_box, self.daily_box, self.weekly_box = QComboBox(), QComboBox(), QComboBox()
        rules = QGridLayout()
        rules.setHorizontalSpacing(16)
        rules.setVerticalSpacing(8)
        for row, (text, box) in enumerate(
            (
                ("Tout garder pendant", self.keep_all_box),
                ("Puis une version par jour jusqu'à", self.daily_box),
                ("Puis une version par semaine jusqu'à", self.weekly_box),
            )
        ):
            box.setAccessibleName(text)
            box.activated.connect(self.save_rules)
            rules.addWidget(label(text), row, 0)
            rules.addWidget(box, row, 1, Qt.AlignmentFlag.AlignLeft)
        rules.setColumnStretch(1, 1)
        self.retention = card(
            label("Conservation des anciennes versions", "section"),
            label(
                "Pour toutes les clés. La version actuelle d'un fichier et les versions"
                " protégées sont toujours gardées. Au-delà de ces durées, une ancienne version"
                " peut être supprimée par « Nettoyer… » (page Supports), jamais sans votre"
                " accord.",
                "muted",
                wrap=True,
            ),
            rules,
        )
        layout.addWidget(self.retention)

        self.startup_box = QCheckBox("Démarrer SyncForge avec Windows, près de l'horloge")
        self.startup_box.clicked.connect(self.toggle_startup)
        self.startup_hint = label(
            "À l'ouverture de votre session, SyncForge démarre sans ouvrir sa fenêtre :"
            " un clic sur son icône près de l'horloge l'ouvre.",
            "muted",
            wrap=True,
        )
        self.startup = card(label("Démarrage", "section"), self.startup_box, self.startup_hint)
        layout.addWidget(self.startup)
        for part in (self.automatic, self.folders_card, self.retention, self.startup):
            part.setVisible(automation is not None)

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
        self.view: AutomationView | None = None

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

    # ----- General settings (09 k) ------------------------------------------------------

    def refresh(self) -> None:
        automation = self._automation
        if automation is None:
            return
        try:
            view = automation.view()
        except SyncForgeError as error:
            self._say(error.message, "warning")
            return
        self.view = view
        if not view.scheduler_available:
            self.automatic_text.setText("Les copies automatiques demandent Windows.")
            self.automatic_button.setText("Activer les copies automatiques")
            self.automatic_button.setEnabled(False)
        elif view.task_present:
            self.automatic_text.setText(
                "Activées. SyncForge passe toutes les 6 heures et à l'ouverture de session,"
                " même fenêtre fermée. À chaque passage, il copie les dossiers dont c'est"
                " l'heure si leur clé est branchée, et vérifie les clés selon leur réglage."
                " Un passage manqué, ordinateur éteint, est rattrapé."
            )
            self.automatic_button.setText("Désactiver les copies automatiques")
            self.automatic_button.setObjectName("secondary")
            self.automatic_button.setEnabled(True)
        else:
            self.automatic_text.setText(
                "Désactivées. Les dossiers ne sont copiés que lorsque vous le demandez"
                " (« Sauvegarder maintenant »)."
            )
            self.automatic_button.setText("Activer les copies automatiques")
            self.automatic_button.setObjectName("primary")
            self.automatic_button.setEnabled(True)
        self.automatic_button.style().unpolish(self.automatic_button)
        self.automatic_button.style().polish(self.automatic_button)

        clear(self.frequencies)
        self.frequency_boxes = {}
        self.frequency_hint.setText(
            "Chaque dossier est copié à cette fréquence lors des passages automatiques."
            if view.task_present
            else "Ces fréquences servent quand les copies automatiques sont activées."
        )
        for row, folder in enumerate(view.folders):
            name = f"{folder.name} · {texts.POLICY[folder.policy]}"
            if folder.stopped:
                name += " · suivi arrêté"
            self.frequencies.addWidget(label(name, wrap=True), row, 0)
            box = QComboBox()
            box.setAccessibleName(f"Fréquence de {folder.name}")
            _choices(box, FREQUENCY_CHOICES, folder.every)
            box.activated.connect(self._frequency(folder.name, box))
            self.frequencies.addWidget(box, row, 1, Qt.AlignmentFlag.AlignLeft)
            self.frequency_boxes[folder.name] = box
        if not view.folders:
            self.frequencies.addWidget(label("Aucun dossier suivi pour l'instant.", "muted"), 0, 0)
        self.frequencies.setColumnStretch(0, 1)

        for box, choices, value in (
            (self.keep_all_box, KEEP_ALL_CHOICES, view.policy.keep_all),
            (self.daily_box, DAILY_CHOICES, view.policy.daily),
            (self.weekly_box, WEEKLY_CHOICES, view.policy.weekly),
        ):
            box.clear()
            _choices(box, choices, value)

        self.startup_box.setEnabled(view.startup_available)
        self.startup_box.setChecked(view.startup_on)
        if not view.startup_available:
            self.startup_hint.setText("Le démarrage avec Windows demande Windows.")

    def _say(self, text: str, style: str = "good") -> None:
        self.message.setText(text)
        self.message.setObjectName(style)
        self.message.style().unpolish(self.message)
        self.message.style().polish(self.message)
        self.message.show()

    def _act(self, action: Callable[[], object], done: str) -> bool:
        try:
            action()
        except SyncForgeError as error:
            self._say(error.message, "warning")
            self.refresh()
            return False
        self.refresh()
        self._say(done)
        return True

    def toggle_automatic(self) -> None:
        automation, view = self._automation, self.view
        if automation is None or view is None:
            return
        if view.task_present:
            if self._confirm(
                "Désactiver les copies automatiques ?",
                "SyncForge supprimera sa tâche du Planificateur de tâches Windows. Plus rien"
                " ne sera copié sans vous. Les fréquences choisies sont gardées pour une"
                " prochaine fois.",
            ):
                self._act(
                    automation.switch_off,
                    "Copies automatiques désactivées : la tâche Windows « SyncForge » est"
                    " supprimée.",
                )
            return
        defaults = automation.defaults()
        lines = [
            "SyncForge créera la tâche « SyncForge » dans le Planificateur de tâches Windows :"
            " un passage toutes les 6 heures et à l'ouverture de session."
        ]
        if defaults.folders:
            lines.append("Copiés chaque jour : " + ", ".join(defaults.folders) + ".")
        if defaults.drives:
            lines.append("Clés vérifiées chaque semaine : " + ", ".join(defaults.drives) + ".")
        lines.append("Les réglages déjà faits ne changent pas.")
        if self._confirm("Activer les copies automatiques ?", "\n\n".join(lines)):
            self._act(
                automation.switch_on,
                "Copies automatiques activées : premier passage dans 5 minutes environ.",
            )

    def _frequency(self, name: str, box: QComboBox) -> Callable[[int], None]:
        def chosen(index: int) -> None:
            automation = self._automation
            if automation is None:
                return
            every = box.itemData(index)
            period = every if isinstance(every, timedelta) else None
            self._act(
                lambda: automation.set_frequency(name, period),
                f"« {name} » : copié à la main seulement."
                if period is None
                else f"« {name} » : copié {texts.period(period)} lors des passages automatiques.",
            )

        return chosen

    def save_rules(self) -> None:
        automation = self._automation
        if automation is None:
            return
        values = [b.currentData() for b in (self.keep_all_box, self.daily_box, self.weekly_box)]
        if not all(isinstance(v, timedelta) for v in values):
            return
        keep_all, daily, weekly = (v for v in values if isinstance(v, timedelta))
        try:
            policy = retention_policy(keep_all, daily, weekly)
        except ValueError as error:
            self._say(str(error), "warning")
            self.refresh()
            return
        self._act(
            lambda: automation.set_policy(policy),
            "Règles de conservation enregistrées pour toutes les clés. Rien n'est supprimé"
            " maintenant : « Nettoyer… », page Supports, montre ce qu'elles permettent.",
        )

    def toggle_startup(self, checked: bool) -> None:
        automation = self._automation
        if automation is None:
            return
        self._act(
            lambda: automation.set_startup(checked),
            "SyncForge démarrera avec Windows, près de l'horloge."
            if checked
            else "SyncForge ne démarrera plus avec Windows.",
        )
