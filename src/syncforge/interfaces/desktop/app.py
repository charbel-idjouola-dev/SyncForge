"""Start the desktop application: ``uv run syncforge-app``.

For now it shows the catalog of the volume lab (``lab-catalog.sqlite3``), read-only.
"""

import sqlite3
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtWidgets import QApplication, QMessageBox

import syncforge
from syncforge.application.ports.automation import StartupEntry, TaskScheduler, Unavailable
from syncforge.application.ports.volumes import ProbedVolume, VolumeProbe
from syncforge.infrastructure.automation import Automation
from syncforge.infrastructure.catalog.database import open_catalog
from syncforge.infrastructure.decisions import Decisions
from syncforge.infrastructure.drive_care import DriveCare
from syncforge.infrastructure.drives import load_drives
from syncforge.infrastructure.first_run import FirstRun
from syncforge.infrastructure.history import History
from syncforge.infrastructure.overview import load_overview
from syncforge.infrastructure.protected_data import ProtectedData
from syncforge.infrastructure.protections import Protections
from syncforge.infrastructure.reports import Reports
from syncforge.infrastructure.restoring import Restorer
from syncforge.infrastructure.versions import Versions
from syncforge.interfaces.cli.lab import lab_folder
from syncforge.interfaces.desktop.background import Background, Runner, immediately, locked
from syncforge.interfaces.desktop.settings import load_settings
from syncforge.interfaces.desktop.single_instance import SingleInstance, ask_to_show
from syncforge.interfaces.desktop.tray import tray_available
from syncforge.interfaces.desktop.window import MainWindow


class NoDrives:
    """Outside Windows no drive is probed (development on macOS)."""

    def list_volumes(self) -> tuple[ProbedVolume, ...]:
        return ()


def default_probe() -> VolumeProbe:
    if sys.platform != "win32":
        return NoDrives()
    from syncforge.infrastructure.platform.windows.probe import WindowsVolumeProbe

    return WindowsVolumeProbe()


def default_automation(folder: Path, clock: Callable[[], datetime]) -> Automation:
    scheduler: TaskScheduler
    startup: StartupEntry
    if sys.platform == "win32":
        from syncforge.infrastructure.platform.windows.automation import (
            WindowsStartup,
            WindowsTaskScheduler,
        )

        scheduler, startup = WindowsTaskScheduler(folder), WindowsStartup()
    else:
        scheduler = startup = Unavailable()
    return Automation(folder / "lab-catalog.sqlite3", scheduler, startup, clock=clock)


def build_window(
    folder: Path,
    probe: VolumeProbe,
    run: Runner = immediately,
    *,
    automation: Automation | None = None,
) -> tuple[MainWindow, sqlite3.Connection]:
    """The window and the catalog it reads (to close when the application quits)."""
    catalog = open_catalog(
        folder / "lab-catalog.sqlite3", application_version=syncforge.__version__
    )

    def clock() -> datetime:
        return datetime.now(UTC)

    window = MainWindow(
        load=lambda: load_overview(catalog, probe, clock()),
        load_drives=lambda: load_drives(catalog, probe, clock()),
        decisions=Decisions(folder / "lab-catalog.sqlite3", probe, pc_store=folder, clock=clock),
        restorer=Restorer(
            folder / "lab-catalog.sqlite3",
            probe,
            protection_root=folder / "Restore protection",
            clock=clock,
        ),
        history=History(folder / "lab-catalog.sqlite3", clock=clock),
        first_run=FirstRun(folder / "lab-catalog.sqlite3", probe, pc_store=folder, clock=clock),
        protections=Protections(
            folder / "lab-catalog.sqlite3", probe, pc_store=folder, clock=clock
        ),
        drive_care=DriveCare(folder / "lab-catalog.sqlite3", probe, clock=clock),
        automation=automation or default_automation(folder, clock),
        protected=ProtectedData(folder / "lab-catalog.sqlite3", clock=clock),
        reports=Reports(folder / "lab-catalog.sqlite3", probe, clock=clock),
        versions=Versions(
            folder / "lab-catalog.sqlite3",
            probe,
            open_folder=folder / "Versions ouvertes",
            clock=clock,
        ),
        run=run,
        clock=clock,
        settings=load_settings(folder),
        settings_folder=folder,
    )
    return window, catalog


def main(argv: Sequence[str] | None = None) -> int:
    """``--hidden`` (start with Windows, D09-f): only the icon near the clock."""
    arguments = list(sys.argv if argv is None else argv)
    hidden = "--hidden" in arguments
    app = QApplication([a for a in arguments if a != "--hidden"])
    app.setApplicationName("SyncForge")
    app.setStyle("Fusion")
    folder = lab_folder()
    folder.mkdir(parents=True, exist_ok=True)
    instance = SingleInstance(folder)
    if not instance.acquire():
        return already_running(instance.name, hidden=hidden)
    background = Background()
    window, catalog = build_window(folder, default_probe(), locked(background, folder))
    instance.on_show = window.open_window
    try:
        if tray_available():
            app.setQuitOnLastWindowClosed(False)  # the cross hides; Quitter is in the tray menu
            window.enable_tray()
        else:
            hidden = False  # no icon to come back with: the window opens
        if not hidden:
            window.show()
            window.open_if_nothing_protected()
        return app.exec()
    finally:
        background.shutdown()
        catalog.close()
        instance.release()


def already_running(name: str, *, hidden: bool, tell: Callable[[str], object] | None = None) -> int:
    """Another SyncForge runs: show its window (09 l), unless started with Windows."""
    if hidden or ask_to_show(name):
        return 0
    (tell or _tell)("SyncForge est déjà ouvert, mais sa fenêtre ne répond pas. Réessayez.")
    return 1


def _tell(text: str) -> None:
    QMessageBox.information(None, "SyncForge", text)


if __name__ == "__main__":
    raise SystemExit(main())
