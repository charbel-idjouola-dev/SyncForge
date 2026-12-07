# Getting Started

Requirements: Git and [uv](https://docs.astral.sh/uv/). uv installs Python 3.14
automatically (the version is pinned in `.python-version`).

```bash
git clone https://github.com/charbel-idjouola-dev/SyncForge.git
cd SyncForge
uv sync --locked --all-groups
uv run syncforge          # prints: SyncForge foundations are ready.
```

Then run the checks listed in [commands.md](commands.md).
