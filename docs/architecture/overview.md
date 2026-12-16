# Architecture overview

SyncForge is organised in layers. Each layer may only depend on the layers above
it in this list, and `tests/unit/test_architecture.py` enforces the rules on the
source code.

| Layer | Package | Depends on | Role |
|---|---|---|---|
| Domain | `syncforge.domain` | nothing | Identifiers, logical paths, entities, states, domain errors |
| Application | `syncforge.application` | domain | Application errors, task management, contracts (ports) |
| Engines | `syncforge.engines` | domain, application | Backup, synchronization, restoration, integrity (from J04) |
| Infrastructure | `syncforge.infrastructure` | all of the above | Platform adapters, SQLite catalog, test doubles |
| Interfaces | `syncforge.interfaces` | all of the above | Desktop application (PySide6) and command line |

The domain, application and engines layers never import Qt, SQLite, Windows APIs,
`os` or `shutil`: the core runs and is tested on any operating system without a
physical disk.

## Key concepts (milestone 01)

- **Typed identifiers** (`domain/identifiers.py`): `FileId`, `VolumeId`, `TaskId`...
  are distinct types, so they cannot be mixed up.
- **Logical paths** (`domain/paths.py`): always relative to a volume root and
  written with `/`. Absolute paths, `..`, backslashes and null characters are refused.
- **File, version, stored copy** (`domain/entities.py`): a logical file, one of its
  content states, and one physical copy of that state on a volume are three
  separate notions.
- **Errors** (`application/errors.py`): every failure has a stable code and a
  `recoverable` flag. Adapters translate technical exceptions and keep the
  original cause (`raise ... from`).
- **Tasks** (`application/tasks/`): a checked state machine.

  ```
  CREATED ──start──> RUNNING ──succeed / fail──> SUCCEEDED / FAILED
     │                  │
     │ cancel           │ cancel requested
     v                  v
  CANCELLED <──confirm── CANCELLING ──work already done──> SUCCEEDED / FAILED
  ```

  Terminal states never change. A requested cancellation is not a confirmed one.
- **Ports** (`application/ports/`): `FileSystem`, `VolumeAdapter` and the four
  engine contracts. Everything outside the core is plugged in through them.
- **Fake volume** (`infrastructure/testing/fake_volume.py`): an in-memory
  `VolumeAdapter` that simulates an unplugged drive, a read-only drive, a full
  drive, a failed read or write and a corrupted read. A refused or interrupted
  operation never leaves a partial change. For automated tests only.

## Volume identity (milestone 02)

- **Manifest** (`application/volumes/manifest_codec.py`): `.syncforge/volume.json`,
  public JSON format protected by a SHA-256 checksum.
- **Identification** (`engines/volume_identity.py`): pure rules combining the
  manifest and system hints (serial number, file system, capacity) into a verdict,
  a confidence level and a state. Only a recognised volume may receive writes.
- **Enrolment** (`application/volumes/enrollment.py`): writes, reads back and
  checks the manifest; never overwrites an existing one.
- **Local adapter** (`infrastructure/platform/common/local_volume.py`): real files,
  atomic writes, links never followed.
- **Windows probe** (`infrastructure/platform/windows/probe.py`): Win32 API through
  `ctypes`, no extra dependency.
- **Lab** (`interfaces/cli/lab.py`): `list` and `enroll` on real drives.

See `docs/milestones/02-volume-identity.md` for the rules and the lab report.

## Catalog and scans (milestone 03)

- **Database** (`infrastructure/catalog/database.py`): SQLite in WAL mode with
  `synchronous=FULL`, numbered migrations, a checked backup before migrating,
  and a refusal to open a newer catalog.
- **Volumes** (`infrastructure/catalog/volumes.py`): known volumes and their
  append-only history (enrolled, seen, label changed, identity restored).
- **Restoration and adoption** (`application/volumes/`): give a volume its
  previous identity after its manifest was deleted; add a volume prepared by
  another catalog. Both need a human confirmation.
- **Scanner** (`engines/scanner.py`): reuses a hash when size and time are
  unchanged, refuses a hash if the file changed while being read, reports new,
  unchanged, modified, missing, moved and unreadable files. A missing file is
  never a deletion; an ambiguous move is never merged.

See `docs/milestones/03-catalog.md` for the schema and the lab report.

## Backup engine (milestone 04)

- **Engine** (`engines/backup.py`): copies into `*.syncforge-part` with SHA-256
  computed on the fly, checks the source did not change, reads the copy back,
  moves the previous copy to `SyncForge Versions` (never deleted), installs the
  new copy, then records everything in one transaction.
- **Catalog** (`infrastructure/catalog/backups.py`, schema v2): backup sets,
  tracked files, operations and the outcome of every file.
- Files deleted from the source keep their copies; unknown files at the
  destination are never overwritten; a full destination stops the run.

See `docs/milestones/04-backup.md` for the protocol and the lab report.

## Retention and clean-up (milestone 05)

- **Rules** (`domain/retention.py`, pure): current and protected versions always
  kept; everything for 7 days, the last of each day up to 30 days, the last of
  each week up to 12 months; anything older is prunable.
- **Clean-up** (`engines/cleanup.py`): deletes only a plan a person confirmed, and
  checks again at the moment of deleting (rules, versions folder, size and
  SHA-256). Deletions go to an append-only log (schema v3).

See `docs/milestones/05-retention.md`.

## One-way mirror (milestone 06)

- **Planner** (`engines/mirror.py`): compares the source with the last recorded
  state; new, modified, certain moves (unique content match), deletions.
- **Engine**: the backup engine with two mirror-only steps, both checked again
  before acting: certain moves reproduced by a rename on the drive, confirmed
  deletions moved to `SyncForge Trash` (never erased).

See `docs/milestones/06-mirror.md`.

## Verified restoration (milestone 07)

- **Planner and engine** (`engines/restore.py`): preview (create, replace,
  identical, blocked, space), copy into a temporary file checked against the
  catalog's SHA-256 twice (reading the drive, reading back), and a verified
  protection copy before any file of the computer is replaced.
- **Journal** (`infrastructure/catalog/restores.py`, schema v5): restore
  operations and the outcome of every file.

See `docs/milestones/07-restore.md`.

## Recovery without SyncForge (milestone 07 b)

- **Recovery files** (`application/volumes/recovery_files.py`): README, JSON
  manifest of every copy (from `infrastructure/catalog/recovery.py`) and the
  stand-alone tool, refreshed in `.syncforge/recovery/` after each run on a drive.
- **Stand-alone tool** (`infrastructure/recovery/recover.py`): Python standard
  library only; list, verify, extract (verified, never overwriting, never writing
  on the drive, optionally at a date).

See `docs/milestones/07b-recovery.md`.

## Automation and drive checks (milestone 08)

- **Schedules** (`domain/schedules.py`, `infrastructure/catalog/schedules.py`):
  period, due, missed runs; `run-due` in the lab runs what is due, asking nothing.
- **Integrity checker** (`engines/integrity.py`): reads back every copy of a
  volume; damaged or missing copies leave the set of valid copies, nothing is
  deleted.

See `docs/milestones/08-automation.md`.

## Two-way synchronisation (milestone 06 b)

- **Decisions** (`domain/sync.py`): content of both sides against the base of
  the last run; never dates.
- **Engine** (`engines/two_way.py`): verified copies both ways, old files kept
  (drive: SyncForge Versions; computer: Sync versions), deletions to a trash only
  when asked, conflicts suspended and resolved by a person.
- **Catalog** (`infrastructure/catalog/sync.py`): pairs, bases, conflicts.

See `docs/milestones/06b-two-way.md` and, for moves, drive checks, clean-up and
recovery of pairs, `docs/milestones/06c-two-way-coverage.md`.

## Contract tests

`tests/contracts/test_filesystem_contract.py` only uses the `VolumeAdapter`
contract and runs against both the in-memory fake and the local adapter.

## Desktop application (milestone 09 a)

- **Summary** (`application/overview.py`): the home screen's judgements (protected,
  needs attention, nothing yet; next automatic task; space levels). The interface
  holds no business rule (D09).
- **Gathering** (`infrastructure/overview.py`): reads the catalog and the
  connected drives (`infrastructure/platform/common/connected.py`, shared with the
  lab). Writes nothing.
- **Window** (`interfaces/desktop/`): PySide6, menu on the left, pages on the right;
  light and dark themes with checked contrasts, `auto` following Windows.

See `docs/milestones/09a-desktop-shell.md`.

## Supports page (milestone 09 b)

- **Drive detail** (`application/drives.py`): connection (recognised, uncertain,
  away), space, contents per followed folder, old versions, what a clean-up would
  free under the retention rules, FAT32 file size limit.
- **Gathering** (`infrastructure/drives.py`): catalog, last check, retention copies
  of backups and two-way pairs; `connected_drives` is shared with the home page.
- **Page** (`interfaces/desktop/drives_page.py`): one card per drive, read-only.

See `docs/milestones/09b-drives-page.md`.

## Décisions page (milestone 09 c)

- **Actions** (`infrastructure/decisions.py`): list conflicts, copy a version for
  viewing, resolve a conflict, find and apply deletions of a mirror or a two-way
  folder (only the ticked ones). Same protections as the lab; each call opens its
  own catalog connection so that it can run in a worker thread.
- **Recovery files** are rewritten after each action
  (`refresh_recovery_files`, shared with the lab).
- **Page** (`interfaces/desktop/decisions_page.py`) and **background runner**
  (`interfaces/desktop/background.py`): one task at a time, buttons disabled while
  it runs, quitting waits for the task in progress.

See `docs/milestones/09c-decisions.md`.

## Restaurer page (milestone 09 d)

- **Rules** (`application/restore.py`): the latest copy of a file, the name search,
  the deleted filter, the request for one older version, the name of the new folder
  (`Documents (restauré le YYYY-MM-DD)`).
- **Actions** (`infrastructure/restoring.py`): list backups and their files from the
  catalog (the drive is not needed to browse), plan, then restore with the engine of
  milestone 08 (fingerprint check, protection of replaced files, space check). Each
  call opens its own catalog connection.
- **Page** (`interfaces/desktop/restore_page.py`).

See `docs/milestones/09d-restore.md`.

## Historique page (milestone 09 e)

- **Journal of two-way synchronisations** (schema v9, `sync_runs` and
  `sync_run_items`): `TwoWaySync.run` opens a run, then closes it as completed,
  partial, cancelled or failed (an error, or a run left open by a crash) with what it
  did to each path. Only new tables: nothing existing is rewritten.
- **Choices** (`application/history.py`): the event shape, the periods (30 days by
  default), the filters, the grouping of runs in a row that changed nothing, the
  clustering of clean-up deletions, the JSON report.
- **Reading** (`infrastructure/history.py`): backups, mirrors and restores
  (`operations`), synchronisations, conflicts decided by a person (not those that
  went away by themselves), drive checks, clean-ups and drive events. Read only,
  except the report the person saves.
- **Page** (`interfaces/desktop/history_page.py`); wording and the text report in
  `interfaces/desktop/texts.py`.

See `docs/milestones/09e-history.md`.

## First-run assistant (milestone 09 f)

- **Rules** (`application/first_run.py`): drive states (ready, new, not removable,
  read-only, uncertain), the lab's names and places on the drive, the simulation
  and its space check (with the engine's 64 MiB reserve), progress and stop request.
- **Service** (`infrastructure/first_run.py`): lists the drives, checks the folder,
  simulates without writing, then prepares a new drive (as `lab enroll`), records the
  backup, mirror or synchronisation and runs its first copy with the engines of
  milestones 04 and 06; the recovery files are rewritten at the end. Progress counts
  the files read; a stop request stops after the file in progress.
- **Window** (`interfaces/desktop/assistant.py`): five steps; it opens by itself while
  nothing is protected and from the "Protéger un dossier" button of the Accueil page.

See `docs/milestones/09f-first-run.md`.

## Copy now, stop following (milestone 09 g)

- **Catalog v10**: table `stopped_protections` (`infrastructure/catalog/following.py`).
  A stopped backup, mirror or synchronisation is never copied, by the application,
  the lab (`backup`, `mirror`, `sync` refuse it) or an automatic task (`run-due`
  skips it); its copies, its files list and its history stay, restorable. Resuming
  removes the mark.
- **Service** (`infrastructure/protections.py`): `run_now` copies a followed folder on
  its own drive with the engines of milestones 04 and 06, as the lab does; deletions
  are never applied (they wait in Décisions); the recovery files are rewritten.
- **Accueil**: "Sauvegarder maintenant", "Arrêter le suivi" (after a confirmation) or
  "Reprendre le suivi" on each card; "Tout sauvegarder" copies, one after the other,
  every followed folder whose drive is connected; a stop button stops after the file
  in progress and skips the folders still waiting. A stopped folder raises no alert.

See `docs/milestones/09g-run-and-stop.md`.

## The icon near the clock (milestone 09 h)

- `interfaces/desktop/tray.py`: the icon (`assets/syncforge.svg`, also the window's
  icon), its menu (Ouvrir SyncForge, Tout sauvegarder, Quitter) and notifications.
- `MainWindow.enable_tray()`: the cross hides the window (a bubble says so once,
  remembered in `desktop-settings.json`); "Quitter" during a copy asks, stops after
  the file in progress and quits once nothing is running (D09.7); a notification
  appears at the end of a copy only when something needs a look and the window is
  hidden. Without a notification area the application behaves as before.

See `docs/milestones/09h-tray.md`.

## Exclusions and the plan before a copy (milestone 09 i)

- **Rules** (`application/exclusions.py`): a name or pattern matches anywhere in the
  folder, a path matches that sub-folder; case ignored; unsafe rules refused.
- **Catalog v11**: table `exclusion_rules` (backups and mirrors only).
- **Applied** wherever a backup or mirror reads its folder: the lab (so `run-due`),
  "Sauvegarder maintenant", and the Décisions page. `ExcludingFolder` never lists an
  excluded file; files known from earlier runs are filtered the same way, so an
  excluded copy is never taken for a deletion. Old copies stay, restorable.
- **Plan** (`Protections.preview`): what a copy would do, computed without writing
  (new, modified, moved, deleted, to the computer, conflicts, size against free space).
- **Accueil**: "Voir avant" and "Exclusions" on each card (`folder_dialogs.py`).

See `docs/milestones/09i-rules-and-plan.md`.

## Actions on a drive (milestone 09 j)

- **`infrastructure/drive_care.py`** (`DriveCare`): check now (integrity of the backup
  copies and of the two-way files, progress, stop; a full check counts as the drive's
  automatic check), the automatic check period, the clean-up preview then the
  clean-up of the versions the owner saw, judged again just before, and the name.
  `delete_old_versions` is shared with the lab's `cleanup`.
- **Catalog v12**: table `drive_names`. A name given in SyncForge wins over the label
  read from the drive (the lab's `list` no longer overwrites it); nothing is written on
  the drive. The change is a `label_changed` event (`by: owner`), shown in Historique.
- **Supports page**: "Vérifier maintenant", "Nettoyer…", "Renommer…" on each card, the
  automatic check chosen in the card (`drive_dialogs.py`). Nothing starts while
  another operation runs; quitting during a check stops it after the file in progress.

See `docs/milestones/09j-drive-actions.md`.

## General settings (milestone 09 k)

- **`infrastructure/automation.py`** (`Automation`): the view of the Réglages page,
  switching the automatic copies on (registers the Task Scheduler task, then gives a
  frequency to what had none: folders once a day, drives checked once a week) or off
  (the task goes, the frequencies stay), the frequency of each folder, the retention
  rules, the start with Windows.
- **Ports** (`application/ports/automation.py`): `TaskScheduler`, `StartupEntry`;
  `Unavailable` outside Windows. Windows (`platform/windows/automation.py`): the task
  "SyncForge" registered by PowerShell as in milestone 08, the `Run` value
  "SyncForge" of the user (`pythonw -m syncforge.interfaces.desktop.app --hidden`).
- **Catalog v13**: table `retention_settings` (one row; weekly `NULL` = for ever),
  read wherever the rules are judged (Supports, Nettoyer, the lab).
- **One writer at a time** (`infrastructure/run_lock.py`): every background task of
  the application and `run-due` take the same lock file; `run-due` skips its turn
  (logged), the application says an automatic pass is running.

See `docs/milestones/09k-settings.md`.

## One SyncForge at a time (milestone 09 l)

`interfaces/desktop/single_instance.py`: the first SyncForge holds `app.lock` next to
the catalog (`QLockFile`, taken over when its process is gone) and listens on a local
socket named after the user. A second one started by hand asks it to show its window
and quits; started with Windows (`--hidden`) while one runs, it just quits.

See `docs/milestones/09l-single-instance.md`.

## Données protégées (milestone 09 m)

`application/protected.py` judges each file of a followed folder by its copies
(`judge`): only different drives count (D09-g). `infrastructure/protected_data.py`
lists the computer's files (size and time only) against the last backup or mirror
version and the two-way base. `interfaces/desktop/protected_page.py` shows the folders,
a folder's files (most at risk first) and a file's copies. Reads only.

See `docs/milestones/09m-protected-data.md`.

## Historique des versions (milestone 09 n)

`application/versions.py` holds the versions of one file (`VersionLine`, newest first)
and the comparison of two (`compare`: line by line for a text up to 2 MB, otherwise
size and fingerprint). `infrastructure/versions.py` (`Versions`) reads them from the
catalog (every stored copy of the file, whatever its state, and for a two-way pair the
drive file and the kept copies), protects or unprotects a backup or mirror version
(D03.5, catalog only), and copies a version out of the drive (open, export) checking
its fingerprint; it never writes on the drive. `interfaces/desktop/versions_dialog.py`
is the window, opened from Données protégées and from Restaurer.

See `docs/milestones/09n-versions.md`.

## Points de restauration (milestone 09 o)

`application/restore.py` (`RestorePoint`, `PointContent`) and `Restorer.points` /
`Restorer.point` in `infrastructure/restoring.py`: every completed pass of a backup or
mirror is a point (D08.9, D09-i). Its files are the items of that pass (files deleted
from the computer before it are not); each file's version is the latest one created up
to the end of the pass, if an available copy of it is still on the drive (else the
point is incomplete). The Restaurer page lists the points and hands the point's files
to the usual plan, confirmation and restore: nothing is ever deleted.

See `docs/milestones/09o-restore-points.md`.

## Rapports and the person's decisions (milestone 09 p)

Catalog v14 adds `decision_log`, append-only: what the person decided (conflicts,
confirmed deletions, protected versions, exclusion rules, folders stopped or resumed,
drives renamed, clean-ups, automatic copies, frequencies, retention rules, start with
Windows). The migration copies in what the older tables already knew. Each service
that carries out a decision records it (`SqliteDecisionLog.record`), apart from the
technical journal (operations, runs, checks), as D09.6 asks.

`application/reports.py` builds the summary of a period (`summarise`) from the
history events, the protected data and the drives; `technical` is its JSON.
`infrastructure/reports.py` gathers them; `interfaces/desktop/reports_page.py` shows
them and exports the report (TXT or JSON).

See `docs/milestones/09p-reports.md`.

## External disks and several folders (milestone 09 q)

`DriveType` gains `EXTERNAL` and `VIRTUAL`, decided by the Windows probe
(`classify_fixed`: any doubt stays `FIXED`). `may_hold_copies`
(`infrastructure/platform/common/external_drives.py`) is the only place that says which
kinds of drive may be written; external disks are off by default.
`FirstRun.simulate_all` / `start_all` protect several folders in a row (`Batch`), with
distinct names (`Photos (2)`).

See `docs/milestones/09q-drives-and-folders.md`.
