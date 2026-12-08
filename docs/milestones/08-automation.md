# Milestone 08: automation and drive checks

Goal: backups and mirrors run without anyone thinking about them (D07.3,
D07.4), and every drive is read back regularly so that a damaged copy is found
before it is needed (D04.2). Decisions D07-c and D07-d of 2026-12-08.

## Automatic tasks

- A task is either **a backup or mirror** (default every day) or **a check of a
  drive** (default every week). The period is set per task: `6h`, `1d`, `7d`...
  at least one hour.
- `run-due` runs every task that is due, **asking nothing**:
  - a task whose drive is not connected waits; it runs at the first pass where
    the drive is there;
  - runs missed while the computer was off are **reported and run once**
    (D07.4), never replayed one by one;
  - a backup that fails is **tried again at the next pass**; a check that finds
    damage did its work and waits for its next period;
  - an automatic mirror **never sends a file to SyncForge Trash**: deletions are
    reported, and only a run by hand with a typed YES moves them (D02-b);
  - an unknown or no longer recognised drive is never written (D05.8);
  - one automatic run at a time (lock file, considered stale after 12 hours);
  - everything is appended to `automatic-runs.log` next to the catalog, with any
    unexpected error.
- The **Windows Task Scheduler** calls `run-due` **every 6 hours and at logon**,
  and catches up a pass missed while the computer was off. The owner creates and
  removes the task himself (commands below).

## Drive check (D04.2)

- `verify <drive>` reads back every copy the catalog places on a recognised
  drive and compares its size and SHA-256. Read-only on the drive.
- A damaged copy becomes `suspect`, a missing one `missing`: it is **never used
  again** as a valid copy (not "unchanged" for a backup, not for clean-up, not in
  the recovery manifest). The next backup copies the file again if it is still on
  the computer. **Nothing is deleted.**
- Each check is recorded (`verifications`: when, how many verified, damaged,
  missing), and the recovery files of the drive are refreshed.

## Catalog (schema v6)

| Table | Role |
|---|---|
| `schedules` | kind (backup, verify), backup set or volume, period, last run and result |
| `verifications` | history of drive checks |

## Task Scheduler (Windows, without administrator rights)

Create (PowerShell, in the SyncForge folder):

```powershell
$python = "$PWD\.venv\Scripts\pythonw.exe"
$action = New-ScheduledTaskAction -Execute $python `
  -Argument "-m syncforge.interfaces.cli.lab run-due" -WorkingDirectory $PWD
$every6h = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) `
  -RepetitionInterval (New-TimeSpan -Hours 6)
$logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
  -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew `
  -ExecutionTimeLimit (New-TimeSpan -Hours 4)
Register-ScheduledTask -TaskName "SyncForge lab" -Action $action `
  -Trigger $every6h, $logon -Settings $settings
```

Run it now: `Start-ScheduledTask -TaskName "SyncForge lab"`. Remove it:
`Unregister-ScheduledTask -TaskName "SyncForge lab" -Confirm:$false`.

`pythonw.exe` opens no window. The log is
`%LOCALAPPDATA%\SyncForge\automatic-runs.log`.

## Not in this milestone

Launch when a drive is plugged in (a pass at logon and every 6 hours covers it
for now), notifications, the scheduler inside the future application (D07.3:
the application's own service), two-way synchronisation (06 b).

A damaged copy that a backup sets aside (moved to `SyncForge Versions` before the
good copy is installed) is then **forgotten by the catalog**: the file stays on
the drive, untouched, but it is no longer checked, listed or restored.

## Lab report (2026-12-08)

Windows 11, the USB key `D:` (label `IAMRENAMED`) with `TestSauvegarde` and
`TestMiroir mirror` of the previous milestones. The lab catalog moved to schema
v6 on the first command, with its automatic backup.

| Step | Observed |
|---|---|
| `verify D:` | 6 copies verified, 0 damaged, 0 missing |
| `rapport.txt` overwritten on the key, `verify D:` | 1 damaged (`SyncForge Backups/TestSauvegarde/rapport.txt`), "Nothing was deleted" |
| `backup` | `copied rapport.txt`; the key holds "version 3" again; `verify`: 6 verified, 0 damaged |
| `schedule-backup` x 2, `schedule-verify D:`, `schedules` | 3 tasks (1d, 1d, 7d), never run, due now |
| `run-due` | the three tasks ran without a question; the mirror copied `Photos/plage.txt` (restored in milestone 07 b); 7 copies verified |
| `run-due` again | Nothing is due |
| Task Scheduler task (`pythonw.exe`, every 6 h and at logon), started by hand | `LastTaskResult` 0, `automatic-runs.log`: a new automatic run, nothing due |

Smart App Control did not block `pythonw.exe` of the project environment.
