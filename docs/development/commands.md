# Development Commands

| Purpose | Command | Expected result |
|---|---|---|
| Install | `uv sync --locked --all-groups` | No error |
| Run | `uv run syncforge` | `SyncForge foundations are ready.` |
| Desktop application | `uv run syncforge-app` | The SyncForge window opens |
| Tests | `uv run pytest` | macOS: `745 passed`; Windows: two more, some skipped (symbolic links; virtual disk outside the CI) |
| Coverage | `uv run pytest --cov=syncforge --cov-report=term-missing` | Coverage table |
| Lint | `uv run ruff check .` | `All checks passed!` |
| Format check | `uv run ruff format --check .` | `... files already formatted` |
| Format | `uv run ruff format .` | Files reformatted |
| Types | `uv run pyright` | `0 errors, 0 warnings, 0 informations` |

## Windows with Smart App Control

Smart App Control (or another application control policy) can block the
unsigned launchers that uv creates in `.venv\Scripts` (`os error 4551`).
Run the tools through the signed Python interpreter instead:

| Purpose | Command |
|---|---|
| Run | `uv run python -m syncforge.main` |
| Desktop application | `uv run python -m syncforge.interfaces.desktop.app` |
| Tests | `uv run python -m pytest` |
| Lint | `uv run python -m ruff check .` |
| Types | `uv run python -m pyright` |

Verified on Windows 11 with Python 3.14.8 on 2026-12-08.
Released builds of SyncForge must be code-signed for the same reason.

## Volume identity lab (Windows)

| Purpose | Command |
|---|---|
| Identify connected volumes (read only) | `uv run python -m syncforge.interfaces.cli.lab list` |
| Prepare a USB key | `uv run python -m syncforge.interfaces.cli.lab enroll E:` |
| Add a key prepared by another catalog | `uv run python -m syncforge.interfaces.cli.lab adopt E:` |
| Give a key its identity back | `uv run python -m syncforge.interfaces.cli.lab restore E:` |
| History of a key | `uv run python -m syncforge.interfaces.cli.lab history E:` |
| Scan a key | `uv run python -m syncforge.interfaces.cli.lab scan E:` |
| Back up a folder to a key | `uv run python -m syncforge.interfaces.cli.lab backup C:\path\to\folder E:` |
| Mirror a folder to a key | `uv run python -m syncforge.interfaces.cli.lab mirror C:\path\to\folder E:` |
| Restore files from a key | `uv run python -m syncforge.interfaces.cli.lab restore-files Documents [file or folder] [--version N] [--to C:\folder]` |
| Synchronise a folder both ways | `uv run python -m syncforge.interfaces.cli.lab sync C:\Users\me\Work E:` |
| Decide a conflict | `uv run python -m syncforge.interfaces.cli.lab resolve "Work sync" notes.txt --keep both` |
| Check every copy of a key | `uv run python -m syncforge.interfaces.cli.lab verify E:` |
| Run a backup every day | `uv run python -m syncforge.interfaces.cli.lab schedule-backup Documents --every 1d` |
| Run the tasks that are due | `uv run python -m syncforge.interfaces.cli.lab run-due` |
| Check a key without SyncForge | `python E:\.syncforge\recovery\recover.py verify` |
| List the versions of a file | `uv run python -m syncforge.interfaces.cli.lab versions Documents report.pdf` |
| Protect / unprotect a version | `uv run python -m syncforge.interfaces.cli.lab protect Documents report.pdf 1` |
| Clean old versions of a key | `uv run python -m syncforge.interfaces.cli.lab cleanup E:` |
