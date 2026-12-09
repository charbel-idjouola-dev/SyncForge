# Milestone 09 e: the History page (plan, work in progress)

Owner's choices (2026-12-09): 30 days shown by default; runs that changed nothing
are grouped into one line ("N passages sans changement du ... au ...").

## Sources
- `operations` + `operation_items`: backup (versioned set = Sauvegarde, mirror set =
  Miroir), restore.
- Two-way syncs are not logged as runs yet: catalog migration v9 rebuilds
  `operations` with kind `sync`, a `pair_id` column and the sync item statuses;
  `SyncCatalog` gains begin/record/finish of a run (same pattern as
  `SqliteRestoreLog`), called by `TwoWaySync.run`.
- `sync_conflicts` (resolved, not superseded): conflict decisions.
- `verifications`: drive checks. `copy_deletions` grouped by time: cleanups.
- `volume_events` `enrolled` / `label_changed`: drive events.

## Layers
- `application/history.py`: entry types, period filter, grouping of quiet runs,
  text and JSON report (pure, unit tested).
- `infrastructure/history.py`: `History(catalog_path, clock)`: entries, details.
- `interfaces/desktop/history_page.py`: filters (period, kind, folder, problems
  only), list, detail panel, export TXT / JSON, link to the Restore page.
  Read only: the page never changes a file.
