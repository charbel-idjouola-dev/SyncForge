"""Tests for the initial project foundations."""

from importlib.metadata import version

import pytest

import syncforge
from syncforge.main import main


def test_package_can_be_imported() -> None:
    assert syncforge.__name__ == "syncforge"


def test_package_version_is_defined() -> None:
    assert syncforge.__version__ == "0.14.0"


def test_installed_distribution_version_matches() -> None:
    assert version("syncforge") == syncforge.__version__


def test_main_returns_success_code(capsys: pytest.CaptureFixture[str]) -> None:
    assert main() == 0
    assert "SyncForge foundations are ready." in capsys.readouterr().out
