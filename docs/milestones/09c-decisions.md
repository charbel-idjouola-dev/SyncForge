# Milestone 09 c: the Décisions page

Goal: settle from the application what SyncForge never decides alone (D02-b,
D02-e, D09.3): conflicts of two-way folders and deletions of mirrors and two-way
folders. It is the first page that acts. The owner's choices of 2026-12-09
(decision D09-b): a confirmation window summing up the action, a temporary copy to
compare the versions, and deletions confirmed per folder from a visible list.

## Conflicts

- Each open conflict shows the file, its folder, and both versions: size and
  modification date on the computer and on the drive. *Ouvrir une copie* opens a
  temporary read-only copy (in the system temporary folder): the original is never
  opened. Dates are shown to help; SyncForge never chooses by date.
- *Garder la version du PC*, *Garder la version de la clé*, *Garder les deux*.
  A confirmation window says what happens and where the other version is kept
  (SyncForge Versions on the drive, Sync versions on the computer, or the new name
  `name (key YYYY-MM-DD).ext` of the drive's version). *Annuler* is the default.
- The drive must be connected and recognised with certainty; otherwise the buttons
  are disabled and the page says which drive to plug in.

## Deletions to confirm

- One card per mirror and two-way folder. *Chercher les suppressions* compares
  both sides (reads only) and lists the files deleted on one side, all ticked.
- The owner unticks what he wants to keep, then *Envoyer à la corbeille (N)*. The
  confirmation lists the files, where each goes (SyncForge Trash on the drive, or
  Sync trash in the SyncForge folder of the computer), the files kept, and the other
  changes the same pass carries out (files copied, moves, conflicts put aside).
- Only the ticked deletions are applied; the others stay on both sides and are
  proposed again. Nothing is ever erased.

## Rules

- Actions live in `infrastructure/decisions.py`, with the lab's protections: only a
  removable drive recognised with certainty is written; an old file is always kept;
  only proposed deletions can be confirmed; the recovery files are rewritten after
  each action.
- Work runs in a worker thread, one task at a time; every button waits meanwhile
  (*En cours… Ne débranchez pas la clé.*), and quitting the application waits for
  the task in progress (D09.7).
- A refusal is shown as *Rien n'a été fait*, with the reason. Some reasons come
  from the engine and are in English until the translation milestone (D09.8).

## Tests

471 tests. Counter-checks on 2026-12-09, 10 out of 10 caught:

- unticked deletions applied (mirror, two-way);
- a deletion that was not proposed accepted;
- an action allowed on a drive that is away;
- a temporary copy left writable;
- a conflict resolved without confirmation;
- unticked files sent;
- buttons left active during a task;
- a choice button active with the drive away;
- quitting without waiting for the task.

## Not in this milestone

Running a backup or a synchronisation from the application, restoring (09 d), the
notification area icon (D09.7), English (D09.8).

## Lab on the owner's PC (2026-12-09)

Every functional check passed except one: with the drive unplugged, the disabled
buttons inside a card did not look disabled. The card's own button rules were
more specific than the disabled rule. Fixed, with a test that compares the pixels
of an enabled and a disabled button in a card, in both themes; it fails without the
fix.
