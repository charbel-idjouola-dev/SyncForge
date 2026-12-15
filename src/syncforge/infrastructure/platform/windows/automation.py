"""The Task Scheduler and the "start with Windows" entry, for the current user only.

Neither needs administrator rights. The automatic pass is the task "SyncForge"
(every 6 hours and at logon, catching up a pass missed while the computer was off:
D07-c, the commands of milestone 08). Start with Windows is the value "SyncForge" of
the user's ``Run`` key: the application starts near the clock (``--hidden``, D09-f).
Both run ``pythonw.exe`` of the environment SyncForge runs from, which opens no
window and which Smart App Control lets run.
"""

import base64
import subprocess
import sys
from pathlib import Path

from syncforge.application.errors import SyncForgeError

TASK_NAME = "SyncForge"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "SyncForge"
_NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW: no console flashes under pythonw


def pythonw() -> Path:
    return Path(sys.executable).with_name("pythonw.exe")


def _quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def task_script(python: Path, working_folder: Path) -> str:
    """The PowerShell that registers the automatic pass (as in milestone 08)."""
    return "\n".join(
        (
            f"$action = New-ScheduledTaskAction -Execute {_quote(str(python))}"
            " -Argument '-m syncforge.interfaces.cli.lab run-due'"
            f" -WorkingDirectory {_quote(str(working_folder))}",
            "$every6h = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5)"
            " -RepetitionInterval (New-TimeSpan -Hours 6)",
            '$logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\\$env:USERNAME"',
            "$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable"
            " -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances"
            " IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 4)",
            f"Register-ScheduledTask -TaskName {_quote(TASK_NAME)} -Action $action"
            " -Trigger $every6h, $logon -Settings $settings -Force | Out-Null",
        )
    )


def _run(*command: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=60,
            creationflags=_NO_WINDOW,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SyncForgeError(f"Windows n'a pas répondu ({error}).") from error


def _powershell(script: str) -> subprocess.CompletedProcess[str]:
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return _run(
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-EncodedCommand",
        encoded,
    )


class WindowsTaskScheduler:
    available = True

    def __init__(self, working_folder: Path) -> None:
        self._working_folder = working_folder

    def present(self) -> bool:
        return _run("schtasks.exe", "/Query", "/TN", TASK_NAME).returncode == 0

    def create(self) -> None:
        if not pythonw().is_file():
            raise SyncForgeError(f"Programme introuvable : {pythonw()}.")
        result = _powershell(task_script(pythonw(), self._working_folder))
        if result.returncode != 0 or not self.present():
            detail = (result.stderr or result.stdout).strip().splitlines()
            raise SyncForgeError(
                "Windows a refusé de créer la tâche automatique"
                + (f" : {detail[0]}" if detail else ".")
            )

    def remove(self) -> None:
        if not self.present():
            return
        result = _run("schtasks.exe", "/Delete", "/TN", TASK_NAME, "/F")
        if result.returncode != 0:
            raise SyncForgeError("Windows a refusé de supprimer la tâche automatique.")


def startup_command() -> str:
    return f'"{pythonw()}" -m syncforge.interfaces.desktop.app --hidden'


class WindowsStartup:
    available = True

    def enabled(self) -> bool:
        assert sys.platform == "win32"
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                winreg.QueryValueEx(key, RUN_VALUE)
        except OSError:
            return False
        return True

    def enable(self) -> None:
        assert sys.platform == "win32"
        import winreg

        try:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, startup_command())
        except OSError as error:
            raise SyncForgeError(f"Windows a refusé le démarrage automatique ({error}).") from error

    def disable(self) -> None:
        assert sys.platform == "win32"
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, RUN_VALUE)
        except FileNotFoundError:
            return
        except OSError as error:
            raise SyncForgeError(f"Windows a refusé ({error}).") from error
