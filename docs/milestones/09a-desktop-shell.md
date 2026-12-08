# Milestone 09 a: desktop window and home screen

Goal: the first screen of the application (UI-07, D09.2) on real data, and the
frame every later screen will use. Decided with the owner on 2026-12-08 after the
mock-up of the first screens.

## What it does

- `uv run syncforge-app` (or, under Smart App Control,
  `uv run python -m syncforge.interfaces.desktop.app`) opens the SyncForge window.
- **Menu**: Accueil, Restaurer, Conflits, Supports, Historique, Réglages. Only the
  home page and the settings are filled; the others say what is coming.
- **Home page**, read-only:
  - headline: *Vos fichiers sont protégés*, *Des points demandent votre attention*
    or *Rien n'est encore protégé*, with the number of folders and drives;
  - the next automatic task;
  - each followed folder (backup, mirror, two-way): source, drive, last time done,
    last result, open conflicts, manual or automatic;
  - each drive: connected or not, space used with the D03.7 levels, free space,
    last check, damaged or missing copies;
  - what waits for the owner: conflicts, folders never copied, last run not fully
    successful, damaged copies, a drive getting full;
  - **Actualiser** reads again. It is the only button of the page: nothing is
    started from the application yet.
- **Day and night themes** (Réglages → Apparence): *Automatique* (default, follows
  Windows and changes with it), *Clair*, *Sombre*. The choice is kept in
  `desktop-settings.json` next to the catalog; a damaged file falls back to
  *Automatique*. Every text colour has a contrast of at least 4.5:1 on its
  backgrounds in both themes (WCAG AA, D09.9), checked by the tests.

For now the application shows the **lab catalog** (`lab-catalog.sqlite3`), so the
owner sees the folders and drives of his trials.

## Rules

- The interface only displays `application/overview.py`'s summary: every
  judgement is made there (D09: no business logic in the interface).
- Reading the home page writes nothing on any drive (tested); unrecognised drives
  are never shown as connected.
- Texts are in French, built in `interfaces/desktop/texts.py`; English comes with
  the languages milestone (D09.8).

## Tests

Qt runs without a screen in the tests (`QT_QPA_PLATFORM=offscreen`). Counter-checks
on 2026-12-08: an unreadable colour, a conflict not reported, a button added to the
home page, a theme choice not saved, conflicts not counted from the catalog, and
*Automatique* not following Windows were each caught by the tests (6 out of 6).

## Not in this milestone

The other pages, actions from the application (run a backup, resolve a conflict),
the notification area icon and closing to it (D09.7), the first-launch assistant
(D09.1), English (D09.8).
