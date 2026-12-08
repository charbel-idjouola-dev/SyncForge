# Dependency License Inventory

Working inventory, to be verified against package metadata before any binary
distribution. It is not a legal certification.

| Dependency | Purpose | Scope | License |
|---|---|---|---|
| Python | Runtime | Runtime | PSF-2.0 |
| hatchling | Build backend | Build | MIT |
| pytest | Tests | Development | MIT |
| pytest-cov | Coverage | Development | MIT |
| Ruff | Lint and formatting | Development | MIT |
| Pyright | Static type checking | Development | MIT |
| pywin32 | Windows APIs (optional extra, not used yet) | Windows runtime | PSF-2.0 |
| PySide6-Essentials (with shiboken6) | Desktop interface, Qt Core / Gui / Widgets only | Runtime | LGPL-3.0-only or GPL-2.0-only or GPL-3.0-only (Qt for Python) |

## Before each binary distribution

1. Review the locked versions in `uv.lock`.
2. Check the license of each bundled component.
3. Update `NOTICE` and `third-party-notices.md`.
