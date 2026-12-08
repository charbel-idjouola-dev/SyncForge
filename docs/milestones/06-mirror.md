# Milestone 06: one-way mirror

Goal: a drive that **follows** a folder of the computer (D02, D07), built on the
backup engine, without ever erasing data. Decisions of the project owner
(2026-12-08): D02-a (one-way mirror first, two-way and conflicts in milestone
06 b) and D02-b (a confirmed deletion goes to the trash, never erased).

## Layout on the destination

```
<volume>/SyncForge Mirrors/<folder>/
    Docs/report.pdf                                           follows the source
    SyncForge Versions/Docs/report.syncforge-v20261208-153000.pdf  replaced content
    SyncForge Trash/Docs/old.syncforge-d20261208-160000.pdf        deleted on the source
```

## Plan first (D07.1, D07.2)

Each run compares the source with the last state recorded in the catalog and
shows a plan before acting: new, modified, moved or renamed, deleted from the
computer, unchanged. The first run of a mirror is confirmed after its plan.

| Change on the source | Mirror (automatic) | Mirror (needs a yes) |
|---|---|---|
| New file | copied, verified | |
| Modified file | copied, verified; previous copy to `SyncForge Versions` | |
| Moved or renamed file, **certain** | reproduced by a **rename** on the drive, nothing copied (D07-b) | |
| Moved, but ambiguous | treated as new + deleted | |
| Deleted file | reported, copy kept | copy moved to `SyncForge Trash` |

A move is certain when the content (SHA-256 and size) of exactly one missing
path appears under exactly one new path. Before renaming, the engine checks
again: the new source file still has that content, the old copy is where the
catalog expects it, and nothing is at the new place on the drive. Otherwise it
falls back to copy + deletion proposal: nothing is lost.

Before moving a copy to the trash, the engine checks that it still has the
content the catalog knows; a copy edited on the drive stays where it is.

## Trash and retention

A copy in the trash is never "current". Its age counts from the moment it went
to the trash, and it leaves the drive only through the controlled clean-up of
milestone 05 (7 days kept in full, then the usual rules), after a typed `YES`.

## Catalog (schema v4)

- `backup_sets.policy`: `versioned` (milestone 04) or `mirror`.
- `stored_copies.retired_at`: when a copy went to the trash.
- Operation items gain `moved` and `trashed` (table rebuilt, data kept).
- A versioned backup refuses moves and deletions.

## Lab command

`mirror <folder> <drive>`: plan, confirmation the first time, automatic copies and
renames, a separate yes for deletions.

## Not in this milestone

Two-way synchronisation and conflicts (milestone 06 b), scheduling and
reconnection triggers (milestone 08), name transformations (D06.6).

## Lab report (2026-12-08)

Windows 11, source `C:\Users\…\Desktop\TestMiroir` (NTFS), destination the USB
key `D:` (FAT32). The lab catalog was upgraded from schema v3 to v4 on the way.

| Step | Observed |
|---|---|
| First mirror | plan shown first (3 new), then `YES`: 3 copied, 40 bytes |
| Second run, nothing changed | 3 unchanged, 0 bytes copied |
| `notes.txt` renamed, `budget.txt` moved to `Archives` | plan: 2 moved or renamed; run: `moved: 2`, **0 bytes copied** |
| `Photos/plage.txt` deleted, answer other than `YES` | `kept`, the copy stays in the mirror |
| Same run, `YES` | `trashed`: `SyncForge Trash/Photos/plage.syncforge-d20261208-182408.txt` |
| `notes-2026.txt` modified | 1 modified, 21 bytes copied; old content (11 bytes) in `SyncForge Versions/notes-2026.syncforge-v20261208-181935.txt` |

The old version keeps the time of its first backup (18:19 UTC), before the rename:
the version is the same content, only its name changed.
