"""The main window, its home page and the theme choice, without a screen."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from syncforge.application.drives import DrivesView
from syncforge.application.overview import (
    DriveFacts,
    FolderFacts,
    Overview,
    ScheduleFacts,
    summarise,
)
from syncforge.domain.enums import SetPolicy
from syncforge.infrastructure.decisions import Decisions
from syncforge.infrastructure.first_run import FirstRun
from syncforge.infrastructure.history import History
from syncforge.infrastructure.protections import Protections
from syncforge.infrastructure.restoring import Restorer
from syncforge.interfaces.desktop import window as window_module
from syncforge.interfaces.desktop.app import NoDrives, build_window
from syncforge.interfaces.desktop.background import immediately
from syncforge.interfaces.desktop.settings import DisplaySettings, load_settings
from syncforge.interfaces.desktop.theme import DARK, LIGHT, ThemeChoice, stylesheet
from syncforge.interfaces.desktop.window import PAGES, MainWindow

pytestmark = pytest.mark.desktop
NOW = datetime.now(UTC)


def overview() -> Overview:
    folders = (
        FolderFacts(
            "Documents",
            SetPolicy.VERSIONED,
            "C:\\Docs",
            "KEY",
            NOW - timedelta(hours=1),
            "completed",
            automatic_every=timedelta(days=1),
        ),
        FolderFacts("Work sync", SetPolicy.TWO_WAY, "C:\\Work", "KEY", NOW, None, open_conflicts=1),
    )
    drives = (DriveFacts("KEY", "D:\\", True, 4 * 10**9, 10**9, None, 0),)
    tasks = (ScheduleFacts(NOW - timedelta(hours=1), timedelta(hours=6)),)
    return summarise(folders, drives, tasks, NOW)


def drives() -> DrivesView:
    return DrivesView((), ())


def texts_of(widget: MainWindow) -> list[str]:
    return [child.text() for child in widget.home.findChildren(QLabel)]


@pytest.fixture
def window(qapp: QApplication, tmp_path: Path) -> MainWindow:
    return MainWindow(
        load=overview,
        load_drives=drives,
        decisions=Decisions(tmp_path / "c.sqlite3", NoDrives(), pc_store=tmp_path),
        restorer=Restorer(tmp_path / "c.sqlite3", NoDrives(), protection_root=tmp_path),
        history=History(tmp_path / "c.sqlite3"),
        first_run=FirstRun(tmp_path / "c.sqlite3", NoDrives(), pc_store=tmp_path),
        protections=Protections(tmp_path / "c.sqlite3", NoDrives(), pc_store=tmp_path),
        run=immediately,
        clock=lambda: NOW,
        settings=DisplaySettings(ThemeChoice.LIGHT),
        settings_folder=tmp_path,
    )


def test_home_shows_folders_drives_and_decisions(window: MainWindow) -> None:
    shown = texts_of(window)
    assert "Des points demandent votre attention" in shown
    assert "Documents" in shown and "Work sync" in shown
    assert "Sauvegarde" in shown and "Deux sens" in shown
    assert "1 conflit à trancher dans « Work sync »" in shown
    assert "« KEY » · branché en D:\\" in shown
    assert "75 % utilisé" in shown
    assert any(text.startswith("Prochaine tâche automatique") for text in shown)


def test_home_acts_through_the_assistant_and_the_folder_buttons(window: MainWindow) -> None:
    """09 f: the assistant; 09 g: copy now, stop, resume. Nothing else acts."""
    home = window.home
    shown = sorted(b.text() for b in home.findChildren(QPushButton) if b.isVisibleTo(home))
    assert shown == sorted(
        ["Protéger des dossiers", "Tout sauvegarder", "Actualiser"]
        + ["Sauvegarder maintenant", "Voir avant", "Arrêter le suivi"] * 2
        + ["Exclusions"]  # not for the two-way folder (09 i)
    )
    # The sample drive is not recognised here: nothing can be copied now.
    assert not home.run_all_button.isEnabled()
    assert not any(b.isEnabled() for b in home.run_buttons.values())
    assert not any(b.isEnabled() for b in home.plan_buttons.values())
    assert all(b.isEnabled() for b in home.stop_buttons.values())
    home.protect_button.click()
    assert window.assistant is not None and window.assistant.isVisible()
    assert window.assistant.step == 0
    window.assistant.reject()


def test_refresh_reads_again(qapp: QApplication, tmp_path: Path) -> None:
    calls: list[int] = []

    def load() -> Overview:
        calls.append(1)
        return overview()

    window = MainWindow(
        load=load,
        load_drives=drives,
        decisions=Decisions(tmp_path / "c.sqlite3", NoDrives(), pc_store=tmp_path),
        restorer=Restorer(tmp_path / "c.sqlite3", NoDrives(), protection_root=tmp_path),
        history=History(tmp_path / "c.sqlite3"),
        first_run=FirstRun(tmp_path / "c.sqlite3", NoDrives(), pc_store=tmp_path),
        protections=Protections(tmp_path / "c.sqlite3", NoDrives(), pc_store=tmp_path),
        run=immediately,
        clock=lambda: NOW,
        settings=DisplaySettings(),
        settings_folder=tmp_path,
    )
    window.home.refresh_button.click()
    assert len(calls) == 2


def test_menu_switches_pages(window: MainWindow) -> None:
    for index, name in enumerate(PAGES):
        window.nav[name].click()
        assert window.stack.currentIndex() == index
        assert window.nav[name].isChecked()


def test_choosing_a_theme_applies_and_keeps_it(
    window: MainWindow, qapp: QApplication, tmp_path: Path
) -> None:
    assert qapp.styleSheet() == stylesheet(LIGHT)
    window.settings_page.buttons[ThemeChoice.DARK].click()
    assert qapp.styleSheet() == stylesheet(DARK)
    assert load_settings(tmp_path).theme is ThemeChoice.DARK
    window.settings_page.buttons[ThemeChoice.LIGHT].click()
    assert qapp.styleSheet() == stylesheet(LIGHT)
    assert load_settings(tmp_path).theme is ThemeChoice.LIGHT


def test_automatic_follows_windows(
    window: MainWindow, qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(window_module, "system_is_dark", lambda: True)
    window.settings_page.buttons[ThemeChoice.AUTO].click()
    assert qapp.styleSheet() == stylesheet(DARK)
    monkeypatch.setattr(window_module, "system_is_dark", lambda: False)
    window.apply_theme()  # what Qt calls when Windows changes its colour scheme
    assert qapp.styleSheet() == stylesheet(LIGHT)


def test_a_new_catalog_says_nothing_is_protected(qapp: QApplication, tmp_path: Path) -> None:
    window, catalog = build_window(tmp_path, NoDrives())
    shown = texts_of(window)
    assert "Rien n'est encore protégé" in shown
    assert "Aucune tâche automatique" in shown
    assert (tmp_path / "lab-catalog.sqlite3").exists()
    window.close()
    catalog.close()


def test_opening_supports_reads_the_drives(qapp: QApplication, tmp_path: Path) -> None:
    calls: list[int] = []

    def load_drives() -> DrivesView:
        calls.append(1)
        return drives()

    window = MainWindow(
        load=overview,
        load_drives=load_drives,
        decisions=Decisions(tmp_path / "c.sqlite3", NoDrives(), pc_store=tmp_path),
        restorer=Restorer(tmp_path / "c.sqlite3", NoDrives(), protection_root=tmp_path),
        history=History(tmp_path / "c.sqlite3"),
        first_run=FirstRun(tmp_path / "c.sqlite3", NoDrives(), pc_store=tmp_path),
        protections=Protections(tmp_path / "c.sqlite3", NoDrives(), pc_store=tmp_path),
        run=immediately,
        clock=lambda: NOW,
        settings=DisplaySettings(),
        settings_folder=tmp_path,
    )
    assert calls == []
    window.nav["Supports"].click()
    assert calls == [1]
    assert window.stack.currentWidget() is window.drives


def test_history_is_a_real_page_and_leads_to_restore(window: MainWindow) -> None:
    window.nav["Historique"].click()
    assert window.stack.currentWidget() is window.history
    assert window.history.found.text() == "0 événement"
    assert not window.history.empty_note.isHidden()
    window.history.restore_button.click()
    assert window.stack.currentWidget() is window.restore
    assert window.nav["Restaurer"].isChecked()


def test_the_assistant_opens_by_itself_only_while_nothing_is_protected(
    window: MainWindow,
) -> None:
    opened = window.open_if_nothing_protected()
    assert opened is not None and opened.isVisible()
    opened.reject()


def test_the_assistant_does_not_open_by_itself_once_something_is_protected(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    def protected(_: FirstRun) -> bool:
        return False

    monkeypatch.setattr(FirstRun, "nothing_protected", protected)
    assert window.open_if_nothing_protected() is None
    assert window.assistant is None
