# Milestone 09 d: the Restaurer page

Goal: bring back files from the application. The owner's choices of 2026-12-09
(decision D09-c):

- choose files from a tree, with a name search;
- restore into a new folder by default, or to their original place;
- older versions and deleted files are part of the page.

## The page

- **Backup:** a list of the backups and mirrors, with their original folder and
  whether their drive is connected. Browsing needs only the catalog; restoring needs
  the drive, recognised with certainty.
- **Files:** a tree of the backup. Ticking a folder ticks its files. The tree also
  shows:
  - the size and date of the latest copy of each file;
  - whether the file is still on the computer.

  A search by name and a *deleted files only* filter narrow the tree without losing
  the ticks. A file without any usable copy is shown greyed out.
- **Versions:** clicking a file lists its copies on the drive, newest first: the
  latest copy, older versions, and the copy kept when it was deleted. *Restaurer
  cette version* brings one back under the file's name.
- **Where:** by default a new folder beside the original,
  `Documents (restauré le YYYY-MM-DD)`, numbered if taken. The owner can choose
  another folder, or restore to the original place. There, a file about to be
  replaced is first set aside in `Restore protection`, in the SyncForge folder.

## Rules

- Nothing is written before a summary is confirmed (*Annuler* is the default). The
  summary shows:
  - the destination, and whether a new folder will be created;
  - the files to create, to replace and already identical, and the files that
    cannot be restored;
  - the size to write and the free space.
- Each copy is checked against its fingerprint before it counts as restored; a
  damaged copy is reported, not restored.
- The original folder is never recreated silently, and a destination on the
  backup drive itself is refused.
- When the destination lacks space, nothing is written.
- The work runs in the background, one task at a time; the page waits meanwhile
  (*Ne débranchez pas la clé.*). At the end, *Ouvrir le dossier* opens the
  destination.

Restoring a two-way folder's versions is not part of this milestone (its Sync
versions and Sync trash stay reachable on the drive and on the computer).

## Also fixed

- An unticked box was invisible (the page Décisions of 09 c had the same
  defect). Boxes now show an outline when empty, and a white tick on blue when
  ticked.
- The lists, the search field and the backup list now follow the light and dark
  themes.
- Lab finding: a clicked box kept the focus and drew its label in blue, so an
  unticked filter still looked ticked. The focus is now a neutral outline on the
  box (text colour) and the label keeps its colour; the radio buttons too.

## Tests

The desktop tests now delete their windows at the end of each test: a page left to
the garbage collector, deleted in the middle of a later theme change, crashed Qt in
one test order. The application itself keeps its pages for its whole life (40
rounds of page and theme changes checked).

506 tests. Counter-checks on 2026-12-09, 15 out of 15 caught:

- the latest copy taken from the trash instead of the current copy;
- the deleted filter ignored;
- unticked files restored;
- the new folder not numbered;
- a destination on the backup drive allowed;
- the original folder recreated;
- a restore without enough space;
- replaced files not set aside;
- a plan without the drive;
- no confirmation;
- the button active with the drive away;
- the original place ignored;
- ticks lost by a search;
- the tree left active during a task;
- an unticked box with the focus drawn in blue.
