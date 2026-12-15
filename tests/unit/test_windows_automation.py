"""The commands SyncForge gives Windows for the automatic pass and the start (09 k)."""

from pathlib import Path

import pytest

from syncforge.infrastructure.platform.windows import automation as windows

pytestmark = pytest.mark.unit


def test_the_task_runs_the_automatic_pass_every_6_hours_and_at_logon() -> None:
    script = windows.task_script(
        Path(r"C:\Users\O'Neil\SF\.venv\Scripts\pythonw.exe"), Path("C:\\X")
    )
    assert r"-Execute 'C:\Users\O''Neil\SF\.venv\Scripts\pythonw.exe'" in script
    assert "-Argument '-m syncforge.interfaces.cli.lab run-due'" in script
    assert "-RepetitionInterval (New-TimeSpan -Hours 6)" in script
    assert "New-ScheduledTaskTrigger -AtLogOn" in script
    assert "-StartWhenAvailable" in script and "-MultipleInstances IgnoreNew" in script
    assert "Register-ScheduledTask -TaskName 'SyncForge'" in script and "-Force" in script
    assert "RunLevel" not in script  # never with administrator rights


def test_start_with_windows_opens_only_the_icon(monkeypatch: pytest.MonkeyPatch) -> None:
    python = Path("SF") / ".venv" / "Scripts" / "python.exe"
    monkeypatch.setattr(windows.sys, "executable", str(python))
    pythonw = python.with_name("pythonw.exe")
    assert windows.startup_command() == (
        f'"{pythonw}" -m syncforge.interfaces.desktop.app --hidden'
    )
