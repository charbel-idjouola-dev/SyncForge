# Milestone 09 e: the Historique page

Owner's choices (2026-12-09): the last 30 days at the opening; runs in a row that
changed nothing are grouped into one line ("3 passages, rien de changé").

## What the page shows

Everything SyncForge did, most recent first: backups, mirrors, two-way
synchronisations, restores, conflicts decided by the person, drive checks, clean-ups
of old versions, drives enrolled or renamed.

- Columns: when, action and folder (or drive), result (done, with problems, failed,
  cancelled, running or interrupted), what was done.
- Filters: period (7 days, 30 days, 12 months, everything), kind of action, folder
  or drive, "only the problems". Lines with problems are in bold (never colour
  alone).
- Details of a line: the files changed (at most 500 listed; unchanged files are
  counted, not listed); for grouped runs, each run.
- "Exporter le rapport…": a readable text report (with the files of the lines with
  problems) or a technical JSON report, saved where the person chooses.
- A link to the Restaurer page for the older versions of a file.

The page is read only: it changes no file and no drive.

## Catalog: schema v9

Two-way synchronisations were not journaled run by run. Schema v9 adds
`sync_runs` and `sync_run_items` (only new tables). `TwoWaySync.run` opens a run
and closes it as completed, partial, cancelled, or failed (an error stops it; a run
left open by a crash is closed as failed by the next one). Paths that only had their
reference state updated are not listed.

## Lab finding (2026-12-10)

A file deleted from the computer is reported as "kept" (its copy stays on the
drive) at every backup, so no backup ever looked unchanged and the line "Passages
sans changement" never appeared. A kept copy is no longer a change, and it is now
worded "supprimé de l'ordinateur, copie gardée".

## Tests

537 tests. Counter-checks on 2026-12-09 and 2026-12-10, 18 out of 18 caught:

- the default period not 30 days;
- a single quiet run grouped;
- a failed run counted as quiet;
- problems counted only with a bad status;
- the folder filter ignored;
- the problems filter ignored;
- clean-up deletions not grouped;
- the JSON report without the files;
- conflicts that went away by themselves shown as decisions;
- unchanged files listed in the details;
- a sync run never closed;
- a sync run stopped by an error not closed;
- a run left open by a crash never closed;
- a cancelled export writing a file;
- the Restaurer link not wired;
- the period not passed to the catalog;
- the text report without the files of the problems;
- a copy kept for a file deleted long ago counted as a change.
