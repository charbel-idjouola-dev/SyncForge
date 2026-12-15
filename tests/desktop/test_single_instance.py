"""One SyncForge window at a time (milestone 09 l)."""

import uuid
from pathlib import Path

import pytest
from PySide6.QtCore import QSysInfo
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from syncforge.interfaces.desktop.app import already_running
from syncforge.interfaces.desktop.single_instance import (
    LOCK_FILE,
    SingleInstance,
    ask_to_show,
    server_name,
)

pytestmark = pytest.mark.desktop


def unique() -> str:
    return f"SyncForgeTest-{uuid.uuid4().hex[:12]}"


def wait_for(condition: object, ms: int = 2000) -> None:
    for _ in range(ms // 20):
        if callable(condition) and condition():
            return
        QTest.qWait(20)


def test_a_second_syncforge_shows_the_first_window(qapp: QApplication, tmp_path: Path) -> None:
    name = unique()
    first = SingleInstance(tmp_path, name)
    calls: list[str] = []
    first.on_show = lambda: calls.append("shown")
    assert first.acquire() and (tmp_path / LOCK_FILE).exists()
    second = SingleInstance(tmp_path, name)
    assert not second.acquire()  # the first one holds the lock
    assert ask_to_show(name)
    wait_for(lambda: calls)
    assert calls == ["shown"]
    assert already_running(name, hidden=False) == 0
    wait_for(lambda: len(calls) == 2)
    assert len(calls) == 2
    first.release()
    third = SingleInstance(tmp_path, name)
    assert third.acquire()  # once the first one is gone, a new one runs
    third.release()


def test_started_with_windows_while_one_runs_it_just_quits(
    qapp: QApplication, tmp_path: Path
) -> None:
    name = unique()
    first = SingleInstance(tmp_path, name)
    assert first.acquire()
    assert already_running(name, hidden=True) == 0
    QTest.qWait(200)
    assert first.shown == 0  # nothing pops up at logon
    first.release()


def test_no_answer_is_said(qapp: QApplication) -> None:
    told: list[str] = []
    assert ask_to_show(unique(), attempts=1) is False
    assert already_running(unique(), hidden=False, tell=told.append) == 1
    assert told == ["SyncForge est déjà ouvert, mais sa fenêtre ne répond pas. Réessayez."]


def test_a_lock_left_by_a_crash_is_taken_over(qapp: QApplication, tmp_path: Path) -> None:
    host = QSysInfo.machineHostName()  # a lock of this computer, whose process is gone
    (tmp_path / LOCK_FILE).write_text(f"999999\nSyncForge\n{host}\n", encoding="utf-8")
    instance = SingleInstance(tmp_path, unique())
    assert instance.acquire()
    instance.release()


def test_the_name_is_per_user() -> None:
    name = server_name()
    assert name.startswith("SyncForge-") and all(c.isalnum() or c in "-_." for c in name)
