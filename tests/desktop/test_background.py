"""Slow work runs in a worker thread; the answer comes back in the window's thread."""

import threading
import time

import pytest
from PySide6.QtWidgets import QApplication

from syncforge.interfaces.desktop.background import Background, immediately

pytestmark = pytest.mark.desktop


def wait_for(qapp: QApplication, results: list[object]) -> None:
    deadline = time.monotonic() + 5
    while not results and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)


def test_work_runs_elsewhere_and_answers_here(qapp: QApplication) -> None:
    background = Background()
    results: list[object] = []
    threads: list[str] = []

    def work() -> object:
        threads.append(threading.current_thread().name)
        return 42

    background(work, lambda result: results.append((result, threading.current_thread().name)))
    wait_for(qapp, results)
    background.shutdown()
    assert results == [(42, threading.main_thread().name)]
    assert threads[0] != threading.main_thread().name


def test_an_error_is_handed_over(qapp: QApplication) -> None:
    background = Background()
    results: list[object] = []

    def work() -> object:
        raise ValueError("boom")

    background(work, results.append)
    wait_for(qapp, results)
    background.shutdown()
    assert isinstance(results[0], ValueError)


def test_shutdown_waits_for_the_work_in_progress(qapp: QApplication) -> None:
    background = Background()
    finished: list[bool] = []

    def work() -> object:
        time.sleep(0.2)
        finished.append(True)
        return None

    background(work, lambda _: None)
    background.shutdown()
    assert finished == [True]


def test_immediately_has_the_same_contract() -> None:
    results: list[object] = []
    immediately(lambda: 1, results.append)

    def fail() -> object:
        raise RuntimeError("no")

    immediately(fail, results.append)
    assert results[0] == 1 and isinstance(results[1], RuntimeError)
