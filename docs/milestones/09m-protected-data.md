# Milestone 09 m: protected data (UI-10, UI-11, UI-12)

First milestone of the second batch of screens. A new page of the menu, after
Accueil: **Données protégées**. It answers the main question of D09.2: which files
are not safe yet. Read only: nothing is changed from this page.

## The owner's choices (D09-g, 2026-12-15)

- Each file is judged by its copies, and **only different drives count**: a backup
  and a mirror on the same key are one copy, lost together with the key.
- Five categories: **Plusieurs supports** (current copies on two drives or more),
  **Copie unique** (a current copy on one drive), **Copie plus ancienne** (the file
  changed on the computer since its last copy), **Jamais copié**, **Copie abîmée** (a
  drive check found its copies damaged or missing). Files excluded by the rules are
  counted apart.
- A new page of the menu.

## The page

- **Vos dossiers**: one line per followed folder of the computer, with how many files
  are in each category, and the excluded ones. A folder gone from the computer is said.
- **The folder**: its protections (kind, drive, stopped), a category filter, its files,
  most at risk first (at most 2 000 at once, the rest counted), and "Sauvegarder
  maintenant", which copies it from Accueil (where the copy is followed).
- **The file**: its size and time, what its category means, and each copy: kind,
  drive, current / older / damaged, when it was copied, where it is on the drive.
  "Restaurer…" leads to the Restaurer page.

A copy is current when the file has the same size and time as when it was copied, as
the engines judge it; no file is read. Only the last version of a backup counts: older
versions are for restoring, not for protection.

## Tests

676 tests. Counter-checks on 2026-12-15: 11 out of 11 caught (one missed at first, a
damaged two-way copy: a test was added).

## Lab (2026-12-16, Windows 11)

All steps passed. One finding: in the list of files, a changed file showed "aucun
support" in the Copies column while its copy on "Clé de test" was listed below (the
column only counted current copies). The column now counts every copy by drive and
says its state: "2 supports à jour", "1 support, copie plus ancienne", "1 support,
copie abîmée", "aucune copie".
