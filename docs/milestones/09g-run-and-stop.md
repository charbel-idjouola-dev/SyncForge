# Milestone 09 g: copy now, stop following

Owner's report (2026-12-10): a followed folder could not be stopped. Owner's choices:
a stopped folder keeps its copies, restorable; "Sauvegarder maintenant" on each folder
and "Tout sauvegarder"; deletions found by a mirror or a two-way synchronisation stay
in the Décisions page.

## On the Accueil page

- Each followed folder: **Sauvegarder maintenant** (enabled only when its drive is
  connected and recognised with certainty; otherwise "Branchez la clé « X »") and
  **Arrêter le suivi**.
- **Tout sauvegarder** copies, one after the other, every followed folder whose drive
  is connected.
- During a copy: "Copie de « X » en cours… N fichiers lus · encore M après", and
  **Arrêter après le fichier en cours** (the folders still waiting are not started).
  The other buttons wait. The outcome stays under the headline.
- **Arrêter le suivi** asks first (Annuler by default). The card then says "Suivi
  arrêté … : les copies restent sur « X », restaurables" and offers **Reprendre le
  suivi**.

## Rules

- Same protections as the lab: only the folder's own drive, removable, writable and
  recognised with certainty; the folder of the computer is only read (a two-way
  synchronisation copies from the drive to it, as the lab does); the recovery files
  are rewritten after each copy.
- Deletions are never applied from the Accueil page: "N fichiers supprimés : rien
  n'est effacé, à décider dans la page Décisions."
- A stopped folder: nothing is erased (copies, versions, trash, history); it is still
  listed in Restaurer and Historique; it is refused by the lab (`backup`, `mirror`,
  `sync`), skipped by `run-due` ("stopped in the application, not run"), absent from
  Décisions, and raises no alert; its automatic task no longer counts.

## Catalog: schema v10

Table `stopped_protections` (protection id, kind `set` or `pair`, moment). Nothing
else changes; resuming removes the row.

## Tests

568 tests. Counter-checks on 2026-12-10, 16 out of 16 caught (one missed at first, a
stopped folder still raising alerts: a test was added):

- a stopped folder copied by the application;
- mirror deletions sent to the trash;
- two-way deletions applied;
- another drive used;
- the recovery files not rewritten;
- the stop request ignored;
- a stopped backup accepted by the lab;
- a stopped task run by `run-due`;
- the task of a stopped folder still counted;
- alerts for a stopped folder;
- "protected" with every folder stopped;
- a stopped mirror offered in Décisions;
- no confirmation before stopping;
- "Tout sauvegarder" not stopping after a stop request;
- "Sauvegarder maintenant" enabled without the drive;
- buttons enabled during a copy.
