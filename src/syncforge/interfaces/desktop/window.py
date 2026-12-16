"""Main window: menu on the left, pages on the right (D09.7 comes later)."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCloseEvent, QGuiApplication, QIcon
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
from syncforge.infrastructure.automation import Automation
from syncforge.infrastructure.decisions import Decisions
from syncforge.infrastructure.drive_care import DriveCare
from syncforge.infrastructure.first_run import FirstRun
from syncforge.infrastructure.history import History
from syncforge.infrastructure.protected_data import ProtectedData
from syncforge.infrastructure.protections import Protections
from syncforge.infrastructure.reports import Reports
from syncforge.infrastructure.restoring import Restorer
from syncforge.infrastructure.versions import Versions
from syncforge.interfaces.desktop.assistant import Assistant
from syncforge.interfaces.desktop.background import Runner
from syncforge.interfaces.desktop.decisions_page import DecisionsPage, ask
from syncforge.interfaces.desktop.drives_page import DrivesPage
from syncforge.interfaces.desktop.history_page import HistoryPage
from syncforge.interfaces.desktop.home import HomePage
from syncforge.interfaces.desktop.pages import SettingsPage
from syncforge.interfaces.desktop.protected_page import ProtectedPage
from syncforge.interfaces.desktop.reports_page import ReportsPage
from syncforge.interfaces.desktop.restore_page import RestorePage
from syncforge.interfaces.desktop.settings import DisplaySettings, save_settings
from syncforge.interfaces.desktop.theme import Palette, ThemeChoice, resolve, stylesheet
from syncforge.interfaces.desktop.tray import ICON, TrayIcon
from syncforge.interfaces.desktop.versions_dialog import VersionsDialog
from syncforge.interfaces.desktop.widgets import label

PAGES = (
    "Accueil",
    "Données protégées",
    "Restaurer",
    "Décisions",
    "Supports",
    "Historique",
    "Rapports",
    "Réglages",
)


def system_is_dark() -> bool | None:
    scheme = QGuiApplication.styleHints().colorScheme()
    if scheme is Qt.ColorScheme.Dark:
        return True
    if scheme is Qt.ColorScheme.Light:
        return False
    return None


class _NoDrive:
    """When no probe is given: no drive is seen (tests building the window by hand)."""

    def list_volumes(self) -> tuple[()]:
        return ()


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
        drive_care: DriveCare | None = None,
        automation: Automation | None = None,
        protected: ProtectedData | None = None,
        versions: Versions | None = None,
        reports: Reports | None = None,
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
        self.tray: TrayIcon | None = None
        self._quitting = False
        self._quit_pending = False
        self._quit_app: Callable[[], object] = QApplication.quit
        self._confirm_quit: Callable[[str, str], bool] = ask
        self.setWindowIcon(QIcon(str(ICON)))
        self.home = HomePage(
            load, clock, on_protect=self.open_assistant, protections=protections, run=run
        )
        self.drives = DrivesPage(
            load_drives, clock, care=drive_care, run=run, other_work=self._other_work
        )
        self.decisions = DecisionsPage(decisions, run, clock, on_deletions=self.home.set_pending)
        self._versions = versions
        self.versions_dialog: VersionsDialog | None = None
        self.restore = RestorePage(
            restorer, run, clock, open_versions=self.open_versions if versions else None
        )
        self.history = HistoryPage(
            history, clock, go_restore=lambda: self.show_page(PAGES.index("Restaurer"))
        )
        self.settings_page = SettingsPage(settings.theme, self.set_theme, automation)
        self.reports = ReportsPage(
            reports or Reports(settings_folder / "lab-catalog.sqlite3", _NoDrive(), clock=clock),
            clock,
            go_history=lambda: self.show_page(PAGES.index("Historique")),
        )
        self.protected = ProtectedPage(
            protected or ProtectedData(settings_folder / "lab-catalog.sqlite3", clock=clock),
            clock,
            go_restore=lambda: self.show_page(PAGES.index("Restaurer")),
            copy_now=self.copy_from_protected,
            open_versions=self.open_versions if versions else None,
        )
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
            elif name == "Données protégées":
                page = self.protected
            elif name == "Rapports":
                page = self.reports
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
        elif current is self.settings_page:
            self.settings_page.refresh()
        elif current is self.protected:
            self.protected.refresh()
        elif current is self.reports:
            self.reports.refresh()

    def open_versions(self, source: str, path: str) -> VersionsDialog | None:
        """Historique des versions of one file (09 n), over the window."""
        if self._versions is None:
            return None
        self.versions_dialog = VersionsDialog(
            self._versions, source, path, self._clock, parent=self
        )
        self.versions_dialog.open()
        return self.versions_dialog

    def copy_from_protected(self, names: list[str]) -> None:
        """ "Sauvegarder maintenant" of a folder: the copy runs and is followed on Accueil."""
        self.show_page(PAGES.index("Accueil"))
        self.home.run_now(names)

    @property
    def palette_in_use(self) -> Palette:
        return resolve(self.settings.theme, system_is_dark())

    def apply_theme(self) -> None:
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setStyleSheet(stylesheet(self.palette_in_use))

    def set_theme(self, choice: ThemeChoice) -> None:
        self.settings = replace(self.settings, theme=choice)
        save_settings(self._settings_folder, self.settings)
        self.apply_theme()

    # ----- The icon near the clock (09 h) --------------------------------------------------

    def _other_work(self) -> bool:
        """Something outside the Supports page is being carried out."""
        assistant = self.assistant is not None and self.assistant.running
        return (
            self.home.running is not None
            or self.home.previewing is not None
            or assistant
            or self.decisions.busy
            or self.restore.busy
        )

    @property
    def busy(self) -> bool:
        """A copy, a restore, a decision or an action on a drive is being carried out."""
        return self._other_work() or self.drives.busy is not None

    def enable_tray(
        self,
        *,
        quit_app: Callable[[], object] = QApplication.quit,
        confirm: Callable[[str, str], bool] = ask,
    ) -> TrayIcon:
        """From now on the cross hides the window; SyncForge stays near the clock."""
        self._quit_app = quit_app
        self._confirm_quit = confirm
        self.tray = TrayIcon(
            open_window=self.open_window,
            run_all=self.run_all_from_tray,
            can_run_all=lambda: self.home.run_all_button.isEnabled(),
            quit_app=self.request_quit,
            parent=self,
        )
        self.home.on_changed = self.update_tray
        self.settings_page.offer_notification_test(self.test_notification)
        self.home.on_finished = self.copy_finished
        self.update_tray()
        self.tray.show()
        return self.tray

    def test_notification(self) -> None:
        if self.tray is not None:
            self.tray.notify(
                "SyncForge : essai",
                "Les notifications fonctionnent : SyncForge pourra vous prévenir.",
            )

    def open_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.home.refresh()

    def run_all_from_tray(self) -> None:
        self.home.refresh()  # the drives may have changed while the window was hidden
        self.home.run_all()

    def update_tray(self) -> None:
        if self.tray is None:
            return
        if self.home.running is not None:
            self.tray.set_tooltip(self.home.run_text.text())
        else:
            self.tray.set_tooltip(self.home.headline.text())

    def copy_finished(self, problems: list[str]) -> None:
        """A notification only when something needs a look, and only if the window is hidden."""
        if self.tray is None or not problems or (self.isVisible() and not self.isMinimized()):
            return
        self.tray.notify("SyncForge : à vérifier", "\n".join(problems)[:400])

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.tray is None or self._quitting:
            super().closeEvent(event)
            return
        event.ignore()
        self.hide()
        if not self.settings.tray_hint_shown:
            self.tray.notify(
                "SyncForge reste près de l'horloge",
                "Il continue ici. Pour le fermer : clic droit sur son icône, puis Quitter.",
            )
            self.settings = replace(self.settings, tray_hint_shown=True)
            save_settings(self._settings_folder, self.settings)

    def request_quit(self) -> None:
        """Quit; a copy in progress is never cut in silence (D09.7)."""
        if self._quit_pending:
            return
        if not self.busy:
            self._finish_quit()
            return
        self.open_window()
        if self.home.running is not None:
            text = (
                f"La copie de « {self.home.running} » est en cours. SyncForge l'arrêtera après"
                " le fichier en cours, puis se fermera. Ce qui est copié est gardé."
            )
        elif self.drives.busy is not None and self.drives.stop_button.isVisible():
            text = (
                "Une vérification est en cours. SyncForge l'arrêtera après le fichier en"
                " cours, puis se fermera. Ce qui est déjà vérifié est gardé."
            )
        else:
            text = "Une opération est en cours. SyncForge se fermera dès qu'elle sera finie."
        if not self._confirm_quit("Quitter SyncForge ?", text):
            return
        if self.home.running is not None:
            self.home.stop_run()
        if self.drives.busy is not None and self.drives.stop_button.isVisible():
            self.drives.stop()
        self._quit_pending = True
        self._wait_to_quit()

    def _wait_to_quit(self) -> None:
        if self.busy:
            QTimer.singleShot(300, self._wait_to_quit)
            return
        self._finish_quit()

    def _finish_quit(self) -> None:
        self._quitting = True
        if self.tray is not None:
            self.tray.hide()
        self.close()
        self._quit_app()
