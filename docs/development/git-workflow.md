# Git Workflow

- `main` holds validated changes only and is checked by CI on Windows; the same checks are run locally on macOS before each commit.
- Commit messages are short and describe the actual change
  (`docs: ...`, `chore: ...`, `test: ...`, `ci: ...`, `feat: ...`, `fix: ...`).
- Before pushing, run: `ruff check`, `ruff format --check`, `pyright`, `pytest`.
- Never commit real user data, manifests from real drives, keys or certificates.
