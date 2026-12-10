"""Main window: menu on the left, pages on the right (D09.7 comes later)."""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QHBoxLayout,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

import syncforge
from syncforge.application.drives import DrivesView
from syncforge.application.overview import Overview
from syncforge.infrastructure.decisions import Decisions
from syncforge.infrastructure.first_run import FirstRun
from syncforge.infrastructure.history import History
from syncforge.infrastructure.protections import Protections
from syncforge.infrastructure.restoring import Restorer
from syncforge.interfaces.desktop.assistant import Assistant
from syncforge.interfaces.desktop.background import Runner
from syncforge.interfaces.desktop.decisions_page import DecisionsPage
from syncforge.interfaces.desktop.drives_page import DrivesPage
from syncforge.interfaces.desktop.history_page import HistoryPage
from syncforge.interfaces.desktop.home import HomePage
from syncforge.interfaces.desktop.pages import SettingsPage
from syncforge.interfaces.desktop.restore_page import RestorePage
from syncforge.interfaces.desktop.settings import DisplaySettings, save_settings
from syncforge.interfaces.desktop.theme import Palette, ThemeChoice, resolve, stylesheet
from syncforge.interfaces.desktop.widgets import label

PAGES = ("Accueil", "Restaurer", "Décisions", "Supports", "Historique", "Réglages")


def system_is_dark() -> bool | None:
    scheme = QGuiApplication.styleHints().colorScheme()
    if scheme is Qt.ColorScheme.Dark:
        return True
    if scheme is Qt.ColorScheme.Light:
        return False
    return None


class MainWindow(QMainWindow):
    def __init__(
        self,
        *,
        load: Callable[[], Overview],
        load_drives: Callable[[], DrivesView],
        decisions: Decisions,
        restorer: Restorer,
        history: History,
        first_run: FirstRun,
        protections: Protections,
        run: Runner,
        clock: Callable[[], datetime],
        settings: DisplaySettings,
        settings_folder: Path,
    ) -> None:
        super().__init__()
        self.setWindowTitle(f"SyncForge {syncforge.__version__}")
        self.resize(1180, 780)
        self.settings = settings
        self._settings_folder = settings_folder

        root = QWidget()
        row = QHBoxLayout(root)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(220)
        menu = QVBoxLayout(sidebar)
        menu.setContentsMargins(14, 22, 14, 22)
        menu.setSpacing(4)
        menu.addWidget(label("SyncForge", "brand"))
        menu.addSpacing(16)
        self.stack = QStackedWidget()
        self._first_run = first_run
        self._run = run
        self._clock = clock
        self.assistant: Assistant | None = None
        self.home = HomePage(
            load, clock, on_protect=self.open_assistant, protections=protections, run=run
        )
        self.drives = DrivesPage(load_drives, clock)
        self.decisions = DecisionsPage(decisions, run, clock, on_deletions=self.home.set_pending)
        self.restore = RestorePage(restorer, run, clock)
        self.history = HistoryPage(
            history, clock, go_restore=lambda: self.show_page(PAGES.index("Restaurer"))
        )
        self.settings_page = SettingsPage(settings.theme, self.set_theme)
        self.nav: dict[str, QPushButton] = {}
        group = QButtonGroup(self)
        for index, name in enumerate(PAGES):
            if name == "Accueil":
                page: QWidget = self.home
            elif name == "Réglages":
                page = self.settings_page
            elif name == "Supports":
                page = self.drives
            elif name == "Décisions":
                page = self.decisions
            elif name == "Restaurer":
                page = self.restore
            else:
                page = self.history
            self.stack.addWidget(page)
            button = QPushButton(name)
            button.setObjectName("nav")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _=False, index=index: self.show_page(index))
            group.addButton(button)
            self.nav[name] = button
            if name == "Réglages":
                menu.addStretch(1)
            menu.addWidget(button)
        row.addWidget(sidebar)
        row.addWidget(self.stack, 1)
        self.setCentralWidget(root)
        self.nav["Accueil"].setChecked(True)
        QGuiApplication.styleHints().colorSchemeChanged.connect(self.apply_theme)
        self.apply_theme()
        self.home.refresh()
        self.stack.setFocus()

    def open_assistant(self) -> Assistant:
        """The first-run assistant, over the window (it can be opened again later)."""
        self.assistant = Assistant(
            self._first_run, self._run, self._clock, on_done=self.home.refresh, parent=self
        )
        self.assistant.open()
        return self.assistant

    def open_if_nothing_protected(self) -> Assistant | None:
        """At start: the assistant opens by itself while nothing is protected (D09.1)."""
        return self.open_assistant() if self._first_run.nothing_protected() else None

    def show_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        self.nav[PAGES[index]].setChecked(True)
        current = self.stack.currentWidget()
        if current is self.home:
            self.home.refresh()
        elif current is self.drives:
            self.drives.refresh()
        elif current is self.decisions:
            self.decisions.refresh()
        elif current is self.restore:
            self.restore.refresh()
        elif current is self.history:
            self.history.refresh()

    @property
    def palette_in_use(self) -> Palette:
        return resolve(self.settings.theme, system_is_dark())

    def apply_theme(self) -> None:
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setStyleSheet(stylesheet(self.palette_in_use))

    def set_theme(self, choice: ThemeChoice) -> None:
        self.settings = DisplaySettings(theme=choice)
        save_settings(self._settings_folder, self.settings)
        self.apply_theme()
