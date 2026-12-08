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

## Lab report (2026-12-08)

Windows 11, the USB key `D:` and the pair `TestSync sync` of milestone 06 b.
The lab catalog moved to schema v8. The owner also ran the tests (388 passed,
1 skipped), Ruff and Pyright on the PC.

| Step | Observed |
|---|---|
| `idee.txt` renamed `idees.txt` on the PC | `move_on_key … moved from idee.txt`, 0 bytes copied; renamed on the drive |
| `agenda.txt` changed on the PC | `to_key`; the old drive copy kept (and recorded) in SyncForge Versions |
| `verify D:` | 7 backup copies and 4 sync files verified |
| `idees.txt` edited on the drive | `verify`: 1 edited, 0 damaged; `recover.py verify`: `EDITED`, 10 copies verified, 0 damaged |
| `agenda.txt` content changed on the drive with the same size and time (simulated damage) | `verify`: `damaged SyncForge Sync/TestSync/agenda.txt` |
| `sync` | `repair_key agenda.txt` ("version PC 2" back on the drive, the PC never touched) and `to_pc idees.txt` |
| `recover.py list` | `'TestSync sync' (two_way)`: 3 files, 4 copies |
| `cleanup D: --as-of 2027-12-31`, answer other than YES | the sync pair's old `agenda` copy proposed with those of the mirror; nothing deleted |

### Fix made after the lab

The plan line did not count moves and repairs ("Plan: 0 to the drive…" before a
rename). It now ends with "N moved or renamed, N damaged drive copy(ies) to
repair".
