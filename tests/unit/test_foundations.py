"""Tests for the initial project foundations."""

from importlib.metadata import version

import pytest

import syncforge
from syncforge.main import main


def test_package_can_be_imported() -> None:
    assert syncforge.__name__ == "syncforge"


def test_package_version_is_defined() -> None:
    assert syncforge.__version__ == "0.0.1"


def test_installed_distribution_version_matches() -> None:
    assert version("syncforge") == syncforge.__version__


def test_main_returns_success_code(capsys: pytest.CaptureFixture[str]) -> None:
    assert main() == 0
    assert "SyncForge foundations are ready." in capsys.readouterr().out


def test_domain_has_no_platform_or_gui_dependency() -> None:
    """The domain layer must not pull in Qt, SQLite or Windows modules."""
    import subprocess
    import sys

    code = (
        "import sys, syncforge.domain, syncforge.application, syncforge.engines\n"
        "bad = [m for m in ('PySide6', 'sqlite3', 'win32api', 'pywintypes') if m in sys.modules]\n"
        "raise SystemExit(1 if bad else 0)\n"
    )
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
