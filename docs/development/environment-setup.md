# Environment Setup

- **Python 3.14** is declared in `.python-version` and `pyproject.toml`.
- **uv** manages the virtual environment (`.venv/`) and the lockfile.
- `uv.lock` is committed. Never edit it by hand.

On a fresh clone (macOS or Windows), only run:

```bash
uv sync --locked --all-groups
```

Do **not** run `uv lock` or `uv python pin` on a fresh clone: the lockfile and
Python version are already in the repository.

When dependencies change in `pyproject.toml`:

```bash
uv lock
uv sync --locked --all-groups
```

Windows-only dependencies (pywin32) are an optional extra and are not
installed at this stage.
