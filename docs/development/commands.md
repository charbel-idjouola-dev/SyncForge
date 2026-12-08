# Development Commands

| Purpose | Command | Expected result |
|---|---|---|
| Install | `uv sync --locked --all-groups` | No error |
| Run | `uv run syncforge` | `SyncForge foundations are ready.` |
| Tests | `uv run pytest` | `81 passed` |
| Coverage | `uv run pytest --cov=syncforge --cov-report=term-missing` | Coverage table |
| Lint | `uv run ruff check .` | `All checks passed!` |
| Format check | `uv run ruff format --check .` | `... files already formatted` |
| Format | `uv run ruff format .` | Files reformatted |
| Types | `uv run pyright` | `0 errors, 0 warnings, 0 informations` |
