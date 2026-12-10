# Milestone 09 f: the first-run assistant

Owner's choices (2026-12-10): the assistant opens by itself while nothing is
protected, and from a "Protéger un dossier" button of the Accueil page; it offers
the three policies (backup with versions by default, mirror, two-way); after the
simulation and a confirmation, the first copy runs in the assistant.

## The five steps

1. **The folder**: a folder of the computer (not a whole disk). SyncForge only reads it.
2. **The drive**: the connected drives, each with its state. Only a removable,
   writable drive that is ready (recognised with certainty) or new can be chosen;
   the others are shown greyed with the reason.
3. **The protection**: backup with versions (advised), mirror, two-way, each in one
   sentence with its risk.
4. **The simulation** (nothing written): files and size to copy, destination, free
   space (with the 64 MiB reserve), files already on the drive for a two-way sync,
   unreadable folders, whether the drive will first be prepared. "Lancer la
   protection" stays disabled without enough space or if the folder is already
   protected that way.
5. **The first copy**, after a confirmation (Cancel by default): progress "N fichiers
   sur M", a stop button (after the file in progress), then the outcome. During the
   copy the window cannot be closed.

## Protections

- Nothing is written before the confirmation, not even the preparation of the drive.
- A new drive is prepared as with `lab enroll` (the `.syncforge` folder only, never
  formatted); a drive of uncertain identity, not removable or read-only is never
  written.
- Everything is checked again when the copy starts (the drive may have changed).
- The names and places are those of the lab (`Documents`, `Documents mirror`,
  `Documents sync`; `SyncForge Backups`, `SyncForge Mirrors`, `SyncForge Sync`): the
  lab continues what the assistant started.
- The recovery files on the drive are rewritten after the first copy.

## One folder, several protections

A folder can be protected in several ways (a backup and a mirror, for example): each
protection has its own record in the catalog, its own list of files and its own
folder on the drive, where its versions and its trash also go. Only the same way
twice is refused. Lab question of 2026-12-10, answered by a dedicated test: a file
deleted from the computer and confirmed in the mirror goes to the mirror's trash
only; the backup keeps its copy; each keeps its old versions in its own folder.

## Tests

556 tests. Counter-checks on 2026-12-10, 16 out of 16 caught:

- the mirror not named as in the lab;
- a fixed disk offered;
- a read-only drive offered;
- a drive of uncertain identity offered as new;
- a folder already protected that way accepted;
- an unusable drive accepted at the start;
- a folder on the drive itself accepted;
- the preparation of the drive not announced;
- a copy started without enough space;
- the recovery files not rewritten;
- the stop request ignored;
- the assistant opened although something is protected;
- "Lancer" enabled without enough space;
- unusable drives selectable;
- no confirmation before the copy;
- the window closed during the copy.
