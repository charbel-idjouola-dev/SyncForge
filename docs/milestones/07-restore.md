# Milestone 07: verified restoration

Goal: get files back from a backup or a mirror, **without SyncForge ever becoming
a cause of loss** (D08.3) and with every restored file verified (D08.6).

## What can be restored (D08.1)

- the latest version of one file, of a folder, or of a whole backup / mirror;
- one older version of a file (number shown by `versions`).

Restore points (D08.9), files already sent to a mirror's trash, and the
recovery manifest for use without the catalog (D08.5) come in milestone 07 b.
Until then the drive stays readable with a file explorer (D08-b).

## Where (D08.2)

- By default, to the **original folder** of the backup, under the same relative paths.
- Elsewhere with `--to <folder>`.
- An original folder that no longer exists is **never recreated silently**: the
  restore is refused and `--to` is suggested.

## Preview first (D08.7)

Before anything is written, the plan lists for each file: **create** (nothing
there), **replace** (a different file is there), **identical** (already the right
content, skipped), **blocked** (with the reason: copy missing on the drive, not
enough space…), with the total size, the destination and the space needed. A
typed `YES` is always required.

## Protection of current files (D08.3)

Before a file of the computer is replaced, a **protection copy** is made in
`%LOCALAPPDATA%\SyncForge\Restore protection\<date-time>\<backup>\…` and read
back (SHA-256). If the protection copy cannot be made and verified, that file is
**not replaced** (blocked).

## Verified copy (D08.6)

For each file: copy from the drive into `<name>.syncforge-part` next to the
target, computing SHA-256; read the temporary file back; finalise (rename) only
if both match the SHA-256 recorded in the catalog. Anything else: the temporary
file is removed, the target is untouched, the file is reported failed.

## Interruption and journal (D08.8)

Each file is restored on its own; the operation and every file's outcome are
recorded in the catalog (`restore` operations, schema v5). Running the same
restore again skips the files already identical: only what remains is copied.
A restore with failures is reported **partial**.

## Lab command

`restore-files <backup> [<path>] [--version N] [--to <folder>]`

## Work plan

1. Schema v5 (operation kinds and item statuses), domain types, restore log.
2. Planner and engine with the protection copy and verification; fault tests
   (corrupted copy on the drive, protection impossible, interruption, origin gone).
3. Lab command; lab on the USB key; report and tag `v0.7.0-restore`.

## Lab report (2026-12-08)

Windows 11, the backup `TestSauvegarde` and the mirror `TestMiroir mirror` of the
previous milestones on the USB key `D:`. The lab catalog was upgraded from
schema v4 to v5 on the way.

| Step | Observed |
|---|---|
| Restore the whole backup (`plage.txt` deleted since milestone 04) | preview: 1 to create, 1 already identical; `no` and `yes` (lower case) both cancelled; `YES`: restored, content "photo de plage" |
| `rapport.txt` overwritten with "ERREUR", restore that file | preview: 1 to replace; restored "version 3"; "ERREUR" kept in `%LOCALAPPDATA%\SyncForge\Restore protection\20261208-184928\TestSauvegarde` |
| Version 1 of a mirrored file into another folder (`--version 1 --to`) | 1 to create, restored "mes notes"; the current file of the source untouched |
| Original folder renamed away | refused: "never recreated silently", nothing created |
