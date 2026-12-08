# Milestone 06 c: two-way pairs in checks, recovery and clean-up; moves

Goal: close the limits of milestone 06 b. A two-way synchronisation folder on a
drive is checked, recoverable without SyncForge and cleaned like backups, and a
certain move or rename is reproduced by a rename. The decisions already taken
apply unchanged (D03-a, D03-b, D03-c, D04.2, D07-b, D08.5).

## Moves and renames (D07-b)

A file deleted at one path and new at another, **on the same side**, with
exactly the same content, is a move when it is certain:

- that content matches one deletion and one new file only on that side;
- the other side still has the old path, unchanged, and nothing at the new path.

The other side is then renamed (no copy, no deletion). Otherwise it stays a
deletion (proposed) and a new file (copied).

## Drive check (D04.2)

`verify <drive>` also reads back the drive files of every pair on the drive, and
the old copies the pair keeps there.

- Same size and time as at the last synchronisation but other content: **damaged**.
  The next synchronisation replaces it from the computer; the damaged copy is
  set aside in SyncForge Versions, not followed, never deleted. **Damaged content
  never reaches the computer** (decision: the computer's file wins).
- Another time: the file was **edited on the drive**; it is left to the
  synchronisation, not reported as damage.

## Old drive copies and clean-up (D03)

Copies put aside on the drive (SyncForge Versions, SyncForge Trash of the pair)
are now recorded in the catalog with their SHA-256. `cleanup` applies the same
retention rules to them as to backups (current files always kept), proposes them
with the others, and checks each one again before deleting it. The old files
kept on the computer (`Sync versions`, `Sync trash`) stay for the owner to clean
by hand (D02-c).

## Recovery without SyncForge (D08.5)

The recovery manifest lists every pair (policy `two_way`): its current drive
files and the old copies. Manifest format 2 adds the drive file's time for
current two-way files: `recover.py verify` reports a file **edited** since the
last synchronisation separately (not damaged), and `extract` copies it as it is
now, verified against what it read.

## Catalog (schema v8)

| Change | Role |
|---|---|
| `sync_base.key_suspect` | drive copy found damaged, to repair |
| `sync_kept` | old drive copies kept by a pair: path, copy, SHA-256, size, kind (version, trash), when, deletion |

## Not in this milestone

Several computers on one pair, automatic conflict rules, the application itself.
