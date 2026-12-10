# Milestone 09 h: the icon near the clock

Owner's choices (2026-12-10): the cross hides the window near the clock; a Windows
notification at the end of a copy only when there is a problem.

## Behaviour

- **The cross** hides the window; SyncForge stays near the clock. The first time, a
  bubble says "SyncForge reste près de l'horloge — Pour le fermer : clic droit sur
  son icône, puis Quitter" (remembered in the settings, never shown again).
- **A click** on the icon opens the window again.
- **Right click**: "Ouvrir SyncForge", "Tout sauvegarder" (greyed when no followed
  folder has its drive connected; the drives are read again first) and "Quitter".
- **The tooltip** shows the state of the Accueil ("Vos fichiers sont protégés") or
  the copy in progress ("Copie de « X » en cours… N fichiers lus").
- **Quitter** when nothing runs quits at once. During a copy, a confirmation
  (Annuler by default) explains that SyncForge stops after the file in progress, keeps
  what is copied, then closes; during a restore or a decision, it closes once that is
  finished. A copy is never cut in silence (D09.7).
- **Notification** at the end of a copy only if the window is hidden and something
  needs a look: files not copied, deletions or conflicts waiting, a copy refused.
  Nothing when all went well, or when the outcome is on screen.
- Without a notification area (some systems), the cross quits as before.

## Tests

579 tests. Counter-checks on 2026-12-10, 16 out of 16 caught (two missed at first, the
close not refused and the drives not read again before "Tout sauvegarder": tests
added).

Not tested by the owner yet: stopping a copy in progress (09 g), to be done in this
milestone's lab.
