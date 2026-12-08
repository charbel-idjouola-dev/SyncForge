# Milestone 06 b: two-way synchronisation and conflicts

Goal: a folder of the computer and a folder of a drive follow each other in both
directions (D02.6), without ever losing a version, and a file changed on both
sides waits for a person (D02.4). Decisions D02-c, D02-d and D02-e of 2026-12-08.

## Layout

```
<drive>/SyncForge Sync/<folder>/                files, as on the computer
<drive>/SyncForge Sync/<folder>/SyncForge Versions/   old drive copies
<drive>/SyncForge Sync/<folder>/SyncForge Trash/      drive copies of files deleted on the computer
%LOCALAPPDATA%\SyncForge\Sync versions\<name>\  old computer files (replaced from the drive)
%LOCALAPPDATA%\SyncForge\Sync trash\<name>\     computer files deleted on the drive
```

The pair is named `<folder> sync`. Old files use the names of milestone 04:
`name.syncforge-vYYYYMMDD-HHMMSS.ext` (`-d` for deleted ones).

## Decisions per path

Each followed path has a **base**: the content (SHA-256) both sides had after the
last synchronisation, with the size and time of each side (only to avoid hashing
again). A side has changed when its **content** differs from the base: dates
never decide (D02.4).

| Computer | Drive | Action |
|---|---|---|
| unchanged | unchanged | nothing |
| new or modified | unchanged | copy to the drive (old drive copy to SyncForge Versions) |
| unchanged | new or modified | copy to the computer (old file copied and verified into Sync versions first) |
| modified | modified, same content | base updated |
| modified | modified, different | **conflict**: suspended, both versions kept |
| deleted | unchanged | **proposed**: with YES, the drive copy goes to SyncForge Trash |
| unchanged | deleted | **proposed**: with YES, the computer file is copied into Sync trash, verified, then removed |
| deleted | modified (or the reverse) | the modification wins: copied back |
| deleted | deleted | no longer followed |

## Safety rules

- A copy goes into a `.syncforge-part` file, the source must still have the
  content of the plan (size, time and SHA-256), the copy is read back, then
  installed.
- The destination must still be what the plan saw; otherwise nothing is done for
  that path and the next run decides again (often a conflict).
- An unreadable file or folder is left out of the run: never taken for a deletion.
- Writes on the drive only if it is recognised with certainty (D05.8).
- An automatic run (`run-due`) copies both ways but **never deletes**: deletions
  are reported and wait for a run by hand with YES (D02-d).

## Conflicts (D02-e)

`conflicts "<name>"` lists them with size and time of each side (shown to help;
never used). `resolve "<name>" <file> --keep pc|key|both`, after YES:

- `pc`: the computer's version goes to the drive; the drive's version is kept in
  SyncForge Versions.
- `key`: the drive's version goes to the computer; the computer's is kept in
  Sync versions.
- `both`: the drive's version is renamed `name (key YYYY-MM-DD).ext` on both
  sides, and the computer's version keeps the name on both sides.

A conflict whose file changed again since it was found is refused ("synchronise
again first"). A conflict disappears by itself if both sides come to the same
content.

## Catalog (schema v7)

| Table | Role |
|---|---|
| `sync_pairs` | name, computer folder, drive and folder on the drive |
| `sync_base` | per path: content and size and time of each side after the last run |
| `sync_conflicts` | open and resolved conflicts (pc, key, both, superseded) |
| `schedules` | rebuilt: kind `sync` with its pair |

## Not in this milestone

- Moves and renames in two-way mode: seen as a deletion (proposed) and a new file.
- Two-way pairs are not yet in the recovery manifest, the drive check (`verify`)
  or the clean-up of old versions: their files are plain files, readable in
  Explorer.
- Several computers on the same pair.
- Automatic conflict rules (D02.4: later).

## Lab report (2026-12-08)

Windows 11, the USB key `D:`, a new folder `Desktop\TestSync` (`agenda.txt`,
`courses.txt`). The lab catalog moved to schema v7 on the first command. The
owner also ran the tests (380 passed, 1 skipped), Ruff and Pyright on the PC.

| Step | Observed |
|---|---|
| First `sync` (YES) | 2 to the drive; same files and contents on both sides |
| `agenda.txt` changed and `idee.txt` added on the drive | 2 to the computer; "lundi et mardi" on the PC; the old "lundi" kept as `Sync versions\TestSync sync\agenda.syncforge-v20261208-202208.txt` |
| `courses.txt` deleted on the PC, answer `non` | proposed, the drive copy kept, asked again |
| Same, answer `YES` | drive copy moved to `SyncForge Trash\courses.syncforge-d20261208-202540.txt` |
| `agenda.txt` changed on both sides | 1 conflict waiting; `conflicts` shows both sides (dates for information only) |
| `resolve … --keep both` (YES) | `agenda.txt` = "version PC" and `agenda (key 2026-12-08).txt` = "version cle" |

### Fix made after the lab

New files were reported with the note "deleted on the drive, modified on the
computer: kept" (and the reverse). The note is now given only when a file
modified on one side was deleted on the other.
