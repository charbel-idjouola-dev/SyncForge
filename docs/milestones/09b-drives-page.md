# Milestone 09 b: the Supports page

Goal: see each drive of SyncForge in detail (UI-08 drives, UI-09 drive detail),
read-only, before any action is offered from the application.

## What it shows

One card per drive of the catalog, connected drives first:

- **connection**: *Branché en D:\\* (recognised with certainty: SyncForge may copy
  to it), *Branché en E:\\, identité pas certaine* (SyncForge writes nothing on it,
  D05.8) or *Débranché* (with the last time it was seen);
- **space**: used and total, percentage, bar coloured by the D03.7 levels, and the
  thresholds (70 % to follow, 85 % to watch, 95 % almost full); unknown while the
  drive is away;
- **file system**, with the FAT32 limit (4 GB at most per file);
- **last check** (copies read back, damaged, missing), **automatic check** period,
  date the drive was prepared;
- **contents**: each followed folder (backup, mirror, two-way) with its current
  files and size; old versions and files set aside; protected versions;
- **clean-up**: how many old versions the retention rules (D03) allow to delete
  today and the space freed, or *Rien à nettoyer*. Nothing is deleted from this
  page;
- **damaged or missing copies**: the first ten paths, and what happens to them.

Connected drives that are not SyncForge's are listed apart (*pas préparé pour
SyncForge*). The home page now also shows a drive whose identity is not certain as
connected but not recognised.

## Rules

- All judgements are in `application/drives.py`; the page only displays them (D09).
- Loading the page writes nothing, neither on a drive nor in the catalog (tested).
- The clean-up figure uses exactly the rules of the clean-up command, current
  versions included (an older version of the same day as the current one may go).
- The only button of the page reads again.

## Tests

443 tests. Counter-checks on 2026-12-08, 7 out of 7 caught after two tests were
added (the first run missed a clean-up figure computed without the current versions
and a two-way folder left out of the contents):

- a folder counted with another whose name starts alike;
- the clean-up computed without the current versions;
- FAT32 written in lower case;
- an uncertain drive shown as recognised;
- two-way folders left out of the contents;
- every damaged copy listed instead of the first ten;
- a button added to the page.

## Not in this milestone

Actions (check now, clean up, prepare a new drive), renaming a drive, settling an
uncertain identity from the application.
