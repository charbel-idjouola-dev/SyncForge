# Milestone 09 k: general settings

Owner's choices (2026-12-15, D09-e and D09-f): SyncForge manages its own task in the
Task Scheduler; a frequency per folder; retention rules for every drive; start with
Windows near the clock only. Switching the automatic copies on gives a frequency to
what had none. Added by Claude: the application and the automatic pass never work at
the same time.

## Automatic copies (D07-c updated)

"Activer les copies automatiques" first shows what will happen (the task "SyncForge",
every 6 hours and at logon; the folders that will be copied once a day; the drives
that will be checked once a week), "Annuler" by default. Then SyncForge registers the
task, without administrator rights, as in milestone 08 (`pythonw.exe`, no window).
What was already set does not change. "Désactiver" removes the task after a
confirmation; the frequencies are kept. A refusal of Windows is said and changes
nothing. Outside Windows the card says it needs Windows.

## Frequency of each folder

For each backup, mirror or two-way synchronisation: every 6 hours, once a day, once a
week, or by hand. Changing it keeps the date of the last copy. A period set in the lab
stays shown.

## Retention for every drive (D03-a updated)

Keep everything for 1, 7, 14 or 30 days; then one version a day up to 30, 60 or 90
days; then one a week up to 6 months, 12 months, 2 years or for ever. Default: 7 days,
30 days, 12 months. Used by the Supports page, "Nettoyer…" and the lab's `cleanup`.
Changing the rules deletes nothing.

## Start with Windows

A box in Réglages writes the value "SyncForge" of the user's `Run` key: at logon the
application starts with only its icon near the clock (`--hidden`). Without a
notification area the window opens as before.

## One writer at a time

Every background task of the application (copies, plans, decisions, restores,
checks, clean-ups, the assistant) and the automatic pass take the same lock file
(`run-due.lock`). The automatic pass skips its turn and writes it in
`automatic-runs.log`; the application says "Un passage automatique de SyncForge est
en cours : réessayez dans quelques minutes." A lock older than 12 hours (a crash) is
taken over.

## Catalog: schema v13

Table `retention_settings` (one row).

## Not in this milestone

Only one SyncForge window at a time is not enforced yet: starting it by hand while it
already runs near the clock opens a second one (both share the lock).

## Tests

656 tests. Counter-checks on 2026-12-15: 17 out of 17 caught.

Render: the button of the automatic copies took the whole width of its card; it is
now on the left, like the other buttons.

## Lab (2026-12-15, Windows 11)

All ten steps passed. Step 4: the pass at 19:46 UTC (the task, a few minutes after it
was registered) ran the 8 tasks set at step 3 (6 backups and mirrors, the two-way
synchronisation, the check of "Clé de test"), all completed; the pass started by
hand at 19:51 found "Nothing is due", as expected. `-Tail 20` of the log only showed
that last pass. The task, the `Run` value, the frequencies and the retention rules
behaved as described.
