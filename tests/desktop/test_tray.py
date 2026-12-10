"""The icon near the clock (milestone 09 h): hide, menu, quit safely, notify problems."""

from pathlib import Path

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QSystemTrayIcon
from tests.desktop.test_assistant import Answers, Later
from tests.integration.lab_world import FakeProbe, drive

from syncforge.application.first_run import Progress, StopRequest
from syncforge.application.ports.volumes import ProbedVolume
from syncforge.domain.enums import SetPolicy
from syncforge.infrastructure.first_run import Choice, FirstRun
from syncforge.interfaces.desktop.app import build_window
from syncforge.interfaces.desktop.background import Runner, immediately
from syncforge.interfaces.desktop.settings import load_settings
from syncforge.interfaces.desktop.window import MainWindow

pytestmark = pytest.mark.desktop


PROBES: dict[int, tuple[FakeProbe, ProbedVolume]] = {}


class Quit:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self) -> None:
        self.calls += 1


def setup(
    qapp: QApplication,
    tmp_path: Path,
    *,
    run: Runner = immediately,
    answers: Answers | None = None,
    plugged: bool = True,
    policy: SetPolicy = SetPolicy.VERSIONED,
) -> tuple[MainWindow, Quit, Path]:
    folder = tmp_path / "app"
    folder.mkdir()
    docs = tmp_path / "Documents"
    docs.mkdir()
    (docs / "lettre.txt").write_text("bonjour", encoding="utf-8")
    key = drive(tmp_path / "D", label="MACLE")
    FirstRun(folder / "lab-catalog.sqlite3", FakeProbe(key), pc_store=folder).start(
        Choice(docs, key.mount_point, policy), Progress(), StopRequest()
    )
    probe = FakeProbe(key) if plugged else FakeProbe()
    window, catalog = build_window(folder, probe, run)
    PROBES[id(window)] = (probe, key)
    quit_app = Quit()
    window.enable_tray(quit_app=quit_app, confirm=answers or Answers())
    window.show()
    qapp.processEvents()
    window.destroyed.connect(catalog.close)
    return window, quit_app, docs


def test_without_the_icon_the_cross_closes_as_before(qapp: QApplication, tmp_path: Path) -> None:
    folder = tmp_path / "app"
    window, catalog = build_window(folder, FakeProbe())
    window.show()
    assert window.close() and not window.isVisible() and window.tray is None
    catalog.close()


def test_the_cross_hides_the_window_and_says_so_once(qapp: QApplication, tmp_path: Path) -> None:
    window, quit_app, _ = setup(qapp, tmp_path)
    tray = window.tray
    assert tray is not None
    assert window.close() is False  # the close is refused: SyncForge keeps running
    assert not window.isVisible() and quit_app.calls == 0
    assert tray.messages == [
        (
            "SyncForge reste près de l'horloge",
            "Il continue ici. Pour le fermer : clic droit sur son icône, puis Quitter.",
        )
    ]
    assert load_settings(tmp_path / "app").tray_hint_shown
    tray.activated(QSystemTrayIcon.ActivationReason.Trigger)
    assert window.isVisible()
    window.close()
    assert len(tray.messages) == 1  # only the first time
    tray.activated(QSystemTrayIcon.ActivationReason.DoubleClick)
    assert window.isVisible()


def test_the_menu(qapp: QApplication, tmp_path: Path) -> None:
    window, quit_app, docs = setup(qapp, tmp_path)
    tray = window.tray
    assert tray is not None
    assert [a.text() for a in tray.menu.actions() if a.text()] == [
        "Ouvrir SyncForge",
        "Tout sauvegarder",
        "Quitter",
    ]
    tray.update_menu()
    assert tray.run_all_action.isEnabled()
    assert tray.icon.toolTip() == "SyncForge — Vos fichiers sont protégés"
    (docs / "lettre.txt").write_text("bonjour v2", encoding="utf-8")
    window.hide()
    tray.run_all_action.trigger()
    copy = tmp_path / "D" / "SyncForge Backups" / "Documents" / "lettre.txt"
    assert copy.read_text(encoding="utf-8") == "bonjour v2"
    assert tray.messages == []  # all went well: no notification
    tray.quit_action.trigger()
    assert quit_app.calls == 1 and not tray.icon.isVisible()


def test_copy_all_is_greyed_without_the_drive(qapp: QApplication, tmp_path: Path) -> None:
    window, _, _ = setup(qapp, tmp_path, plugged=False)
    assert window.tray is not None
    window.tray.update_menu()
    assert not window.tray.run_all_action.isEnabled()


def test_quit_during_a_copy_asks_then_waits_for_the_file_in_progress(
    qapp: QApplication, tmp_path: Path
) -> None:
    later = Later()
    answers = Answers(yes=False)
    window, quit_app, docs = setup(qapp, tmp_path, run=later, answers=answers)
    (docs / "lettre.txt").write_text("bonjour v2", encoding="utf-8")
    window.hide()
    assert window.tray is not None
    window.tray.run_all_action.trigger()
    assert window.busy and "Copie de « Documents » en cours" in window.tray.icon.toolTip()

    window.tray.quit_action.trigger()
    assert "« Documents » est en cours" in answers.asked[0] and window.isVisible()
    assert quit_app.calls == 0 and window.home.running == "Documents"  # Annuler: it goes on

    answers.yes = True
    window.tray.quit_action.trigger()
    assert quit_app.calls == 0  # not before the copy stops
    later.finish()
    QTest.qWait(400)
    assert quit_app.calls == 1 and not window.busy
    assert "copie arrêtée à votre demande" in window.home.result_text.text()


def test_a_problem_is_notified_only_while_the_window_is_hidden(
    qapp: QApplication, tmp_path: Path
) -> None:
    window, _, docs = setup(qapp, tmp_path, policy=SetPolicy.MIRROR)
    tray = window.tray
    assert tray is not None
    (docs / "lettre.txt").unlink()
    window.home.run_all()  # window shown: the outcome is on screen, no notification
    assert tray.messages == []
    window.hide()
    tray.run_all_action.trigger()
    ((title, text),) = tray.messages
    assert title == "SyncForge : à vérifier"
    assert "1 fichier supprimé (lettre.txt)" in text


def test_copy_all_from_the_icon_sees_a_drive_plugged_meanwhile(
    qapp: QApplication, tmp_path: Path
) -> None:
    window, _, docs = setup(qapp, tmp_path, plugged=False)
    window.hide()
    probe, key = PROBES[id(window)]
    probe.volumes = (key,)  # plugged while the window was hidden
    (docs / "lettre.txt").write_text("bonjour v2", encoding="utf-8")
    assert window.tray is not None
    window.tray.run_all_action.trigger()
    copy = tmp_path / "D" / "SyncForge Backups" / "Documents" / "lettre.txt"
    assert copy.read_text(encoding="utf-8") == "bonjour v2"


def test_settings_offer_a_notification_try_once_the_icon_exists(
    qapp: QApplication, tmp_path: Path
) -> None:
    folder = tmp_path / "plain"
    plain, catalog = build_window(folder, FakeProbe())
    assert not plain.settings_page.notifications.isVisibleTo(plain.settings_page)
    catalog.close()
    window, _, _ = setup(qapp, tmp_path)
    page = window.settings_page
    assert page.notifications.isVisibleTo(page)
    assert "« Ne pas déranger »" in page.notification_hint.text()
    page.test_notification_button.click()
    assert window.tray is not None
    assert window.tray.messages == [
        ("SyncForge : essai", "Les notifications fonctionnent : SyncForge pourra vous prévenir.")
    ]
