# Milestone 09 j: actions on a drive

Owner's choices (2026-12-15, D09-d): the four actions proposed — check now, automatic
check, clean up, rename. The general settings (automatic copies, frequency per folder,
retention rules, start with Windows, D09-e) follow in milestone 09 k.

## Check now (UI-09)

"Vérifier maintenant" reads back every copy on the drive and compares its SHA-256:
backup and mirror copies, old versions included, and the drive files of two-way
synchronisations. Nothing on the drive is changed (the recovery files of
`.syncforge/` are rewritten, as after every pass). Progress "N sur M copies relues";
"Arrêter après le fichier en cours" stops it, and a stopped check is said as such and
not counted as done. A damaged or missing copy is no longer trusted: the next backup
copies the file again. A complete check counts as the drive's automatic check.
Refused when the drive is not connected or not recognised with certainty.

## Automatic check

A list in the card: "Chaque jour", "Chaque semaine" (the default of D07-d), "Chaque
mois", "Jamais". It works with the drive unplugged; changing the period keeps the date
of the last check. A period set in the lab (for example 3 days) stays in the list.

## Clean up (D03-b, D03-c)

"Nettoyer…" lists every old version the retention rules allow to delete today, with
its date and size, the total and the free space. "Annuler" is the default; "Supprimer
N anciennes versions" deletes them. The rules are judged again just before: a version
protected or kept meanwhile is not deleted, and is listed as kept. Current and
protected versions are never in the list. Refused on a read-only drive.

## Rename

"Renommer…" changes the name SyncForge shows (1 to 40 visible characters, spaces
tidied, not the name of another drive). Nothing is written on the drive: its Windows
name and its identity do not change. The change appears in Historique.

## Catalog: schema v12

Table `drive_names` (drive, name, moment).

## Tests

638 tests. Counter-checks on 2026-12-15: 16 out of 18 caught at the second pass (three
missed at first: deleting versions not chosen, rules not judged again, the default
button; tests added). The two left are equivalent: the clean-up engine judges the
rules itself, and the focused "Annuler" becomes the default button when the window
opens.

Render: the automatic-check list first sat at the end of the action buttons and ran
off a small window; it is now in the card's details.

## After the lab (2026-12-15)

At step 5 the owner was asked to run the lab's `cleanup --as-of` and answer "non";
`YES` was typed instead, and 288 old versions of the test folders were really deleted
(current versions untouched, as the rules require). The instruction was at fault: a
look should never need a command that can delete. The lab's `cleanup` now has
`--list` (lists, asks nothing, deletes nothing), and with `--as-of` it warns that the
date is simulated but the deletion is not.
