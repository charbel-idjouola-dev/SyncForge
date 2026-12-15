# Milestone 09 i: exclusions and the plan before a copy

Owner's choices (2026-12-11): a "Voir avant" button (the copy buttons stay direct);
rules as names, patterns or paths, with suggestions and a sub-folder picker;
backups and mirrors only for now (two-way later, with its own counter-checks).

## Exclusions (UI-05)

- "Exclusions" on the card of a backup or a mirror. A two-way card says "Exclusions :
  pas encore possibles pour une synchronisation deux sens".
- A **name or pattern** (`*.tmp`, `Thumbs.db`, `node_modules`) excludes that name
  anywhere in the folder; a **path** (`Brouillons/Anciens`) excludes that sub-folder
  and everything inside. Case is ignored, as on Windows.
- Suggestions: temporary files (`*.tmp`, `*.temp`), Windows folder files
  (`Thumbs.db`, `desktop.ini`), Office lock files (`~$*`). "Choisir un
  sous-dossier…" fills the path (refused outside the folder or for the folder itself).
- Refused: empty rules, `..`, a drive letter, a rule that would exclude everything.
- Effect from the next copy: an excluded file is no longer copied; a copy made before
  stays on the drive, restorable, and is never proposed for deletion (mirror). The lab
  and the automatic tasks follow the same rules.

## Plan before a copy (UI-15)

"Voir avant" computes, without writing anything: new and modified files (to the
drive), moves (mirror, two-way), files from the drive (two-way), deletions (backup:
the copies stay; mirror and two-way: to decide in Décisions), conflicts, unchanged
files, size to copy against the free space, the rules applied and unreadable folders.
"Lancer la copie" starts the copy (refused without enough space); "Fermer" (the default)
changes nothing. A backup does not rename: a renamed file shows as a new copy, the old
copy staying.

## Catalog: schema v11

Table `exclusion_rules` (backup or mirror, rule, moment), in the order added.

## Tests

613 tests. Counter-checks on 2026-12-11, 19 out of 19 caught (three missed at first, a
backup plan's renames, the plan ignoring rules for files copied before, Décisions
copying an excluded file when applying a deletion: tests added).

Render: on a small window the cards and their buttons were squeezed; the Accueil now
takes the height its wrapped texts need, with a scroll bar.
