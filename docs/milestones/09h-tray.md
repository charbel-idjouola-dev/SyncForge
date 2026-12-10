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

## After the lab (2026-12-10)

- **No notification seen on the owner's computer** (neither the first-close bubble
  nor the problem one; what read "Des points demandent votre attention" was the
  icon's tooltip). The code asks Windows to show them; Windows settings can silence
  them (notifications off, "Ne pas déranger", or Python not allowed). Réglages now has
  a "Notifications" card with "Essayer une notification" and where to look in Windows.
- **History**: a run that first notices a file deleted from the computer (its copy
  kept on the drive) was grouped with the "Passages sans changement". It is now shown
  on its own line; the following runs, which keep the same copy, stay quiet.
- Stopping a copy in progress (09 g) was validated by the owner: 14 then 186 files.

## Tests

581 tests. Counter-checks on 2026-12-10, 16 out of 16 caught (two missed at first, the
close not refused and the drives not read again before "Tout sauvegarder": tests
added).

