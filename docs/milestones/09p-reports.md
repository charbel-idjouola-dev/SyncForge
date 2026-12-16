# Milestone 09 p: reports (UI-25, UI-26)

Last milestone of the second batch of screens (D09.6).

## The owner's choices (D09-j, 2026-12-16)

- A new page **Rapports** in the menu, after Historique.
- A **summary of a period** (7 days, 30 days, 12 months, since the start): protection
  today (the five categories of D09-g, and the excluded files); for each folder the
  passes, files copied, volume, passes failed or incomplete and files not copied; for
  each drive the checks, damaged copies found, old versions cleaned and space;
  restores and conflicts decided; what went wrong (the detail, UI-26). Exported as text
  or JSON.
- **The person's decisions, apart** from the technical journal (D09.6).

## The journal of decisions (catalog v14)

`decision_log` is append-only (it can be neither changed nor emptied). From 0.25 on,
SyncForge records: conflicts decided, deletions confirmed (how many out of how many
proposed), versions protected or no longer protected, exclusion rules added or removed,
folders no longer followed or followed again, drives renamed, clean-ups confirmed,
automatic copies switched on or off, frequencies, automatic checks, retention rules,
start with Windows.

The migration to v14 copies in what the catalog already knew: conflicts the person
decided (not those that went away by themselves), protected versions, exclusion rules,
folders stopped, drive names (the old name was not kept). Deletions confirmed,
protections removed and settings changed before 0.25 were not recorded and cannot be
found again (the lab found a version protected in 09 n that was no longer protected
before the migration: the backup `before-v14.bak` showed no protection either). As for every
migration, the catalog is first copied (`lab-catalog.sqlite3.before-v14.bak`).

## Lab finding before the lab

A drive's fill ratio could be shown as "-7915 %" when the recorded capacity and the
free space did not come from the same disk (seen in the tests). A ratio that does not
agree with the figures is no longer shown. A pass the person stopped is not counted as
failed. The number of excluded files is always shown, 0 included, as in Données
protégées.

## Tests

719 tests. Counter-checks on 2026-12-16: 15 out of 15 caught (three missed at first:
failed passes, the wrong ratio, conflicts gone by themselves copied into the journal;
tests were added).
