"""The icon near the Windows clock (milestone 09 h).

Closing the window hides it; SyncForge stays here. Its menu opens the window,
copies every followed folder whose drive is connected, or quits. A notification
appears only when something needs a look (owner's choice of 2026-12-10).
"""

from collections.abc import Callable
from pathlib import Path

from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon, QWidget

ICON = Path(__file__).with_name("assets") / "syncforge.svg"


def tray_available() -> bool:
    return QSystemTrayIcon.isSystemTrayAvailable()


class TrayIcon:
    def __init__(
        self,
        *,
        open_window: Callable[[], object],
        run_all: Callable[[], object],
        can_run_all: Callable[[], bool],
        quit_app: Callable[[], object],
        parent: QWidget | None = None,
    ) -> None:
        self.icon = QSystemTrayIcon(QIcon(str(ICON)), parent)
        self._can_run_all = can_run_all
        self.menu = QMenu(parent)
        self.open_action = QAction("Ouvrir SyncForge", self.menu)
        self.open_action.triggered.connect(open_window)
        self.run_all_action = QAction("Tout sauvegarder", self.menu)
        self.run_all_action.triggered.connect(run_all)
        self.quit_action = QAction("Quitter", self.menu)
        self.quit_action.triggered.connect(quit_app)
        self.menu.addAction(self.open_action)
        self.menu.addAction(self.run_all_action)
        self.menu.addSeparator()
        self.menu.addAction(self.quit_action)
        self.menu.aboutToShow.connect(self.update_menu)
        self.icon.setContextMenu(self.menu)
        self._open_window = open_window
        self.icon.activated.connect(self.activated)
        self.icon.setToolTip("SyncForge")
        self.messages: list[tuple[str, str]] = []
        """Every notification shown, in order (read by the tests)."""

    def activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        """A click (or a double click) on the icon opens the window."""
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._open_window()

    def update_menu(self) -> None:
        self.run_all_action.setEnabled(self._can_run_all())

    def show(self) -> None:
        self.icon.show()

    def hide(self) -> None:
        self.icon.hide()

    def set_tooltip(self, text: str) -> None:
        self.icon.setToolTip(f"SyncForge — {text}"[:120])

    def notify(self, title: str, text: str) -> None:
        self.messages.append((title, text))
        self.icon.showMessage(title, text, QSystemTrayIcon.MessageIcon.Information, 10_000)
