# Milestone 09 o: restore points (UI-20 to UI-24)

Third milestone of the second batch of screens (D08.1, D08.9).

## The owner's choices (D09-i, 2026-12-16)

- **Each pass of a backup or a mirror that went well is a point**: the version of each
  file at that moment. A point is **incomplete** when the clean-up removed (or a check
  found damaged) some of those versions; the files concerned are listed.
- Restoring a point **never deletes anything** (D08.3): files added since stay where
  they are, and are counted apart.
- In the **Restaurer** page: "Des fichiers ou des versions" or "Un point de
  restauration : le dossier à une date".

## In the page

- The points of the chosen backup, most recent first ("15 déc. 2026 à 19:46 — 128
  fichiers"), and what the chosen one holds: how many files, how many were added since
  (never touched), which files are missing from an incomplete point.
- The point's files are all ticked; some can be unticked. Then the usual path: the
  plan (simulation, UI-22), the confirmation, which says that files added since are
  not touched, the progress (UI-23) and the result (UI-24). The default destination
  stays a new folder beside the original; at the original place, every replaced file is
  first put aside (Restore protection).

A pass that was stopped, failed or only partly done is not a point. Files deleted from
the computer before a pass are not in its point.

## Tests

703 tests. Counter-checks on 2026-12-16: 9 out of 9 caught (two missed at first, a
stopped pass taken as a point and the incomplete files not said in the confirmation:
tests were added).
