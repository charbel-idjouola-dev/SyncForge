# SyncForge

**Intelligent Local Data Protection & Synchronization**

SyncForge is a desktop application that protects, synchronizes and keeps the
history of local data across a PC, external drives and USB keys: versioned
backups, integrity checks, controlled synchronization and safe restoration.

> **Status: foundations stage.** Nothing here is ready to protect real data yet.

## Core principles

- **Data protection first**: no destructive operation without prior protection.
- Backup and synchronization are two separate mechanisms sharing one catalog.
- Semi-automatic: SyncForge proposes, the user validates sensitive operations.
- Local-first: no file ever leaves the machine.
- Backups stay readable **without SyncForge** (plain folders, documented format).

## Platforms

- **V1 target:** Windows 11 (64-bit).
- macOS is used to develop and test the portable core.

## Tech stack

Python 3.14 · PySide6 (planned) · SQLite (planned) · pytest · Ruff · Pyright · uv · GitHub Actions

## Getting started

```bash
git clone https://github.com/charbel-idjouola-dev/SyncForge.git
cd SyncForge
uv sync --locked --all-groups
uv run syncforge
```

More: [docs/development](docs/development/getting-started.md).

## Roadmap

12 milestones, from foundations (J00) to a distributable V1: volume identity,
SQLite catalog, backup engine, retention, synchronization, restoration,
automation and CLI, user interface, hardening and packaging.

## License

Copyright (C) 2026 Idjouola Charbel A.A.
Licensed under the **GNU General Public License v3.0 only**. See [LICENSE](LICENSE).
External code contributions are currently closed: see [CONTRIBUTING.md](CONTRIBUTING.md).
