# Milestone 09 l: one SyncForge at a time

Since 09 k SyncForge can start with Windows, near the clock. Starting it again by hand
opened a second window on the same catalog. Now:

- the first SyncForge holds `app.lock` next to the catalog (`%LOCALAPPDATA%\SyncForge`)
  and listens on a local socket `SyncForge-<user>` (each Windows user has their own);
- a second SyncForge started by hand does not open: the window of the first one comes
  to the front (even if it was hidden near the clock), and the second one quits;
- started with Windows (`--hidden`) while one already runs, it quits without showing
  anything;
- a lock left by a crash (its process is gone) is taken over at the next start;
- if the running SyncForge does not answer, a message says so.

The lab (command line) and the automatic pass are not concerned: they share the other
lock (`run-due.lock`, 09 k) with the application.

## Tests

661 tests. Counter-checks on 2026-12-15: 6 out of 6 caught.

Found by the Windows CI: the bytes "show" sent by a second SyncForge that quits at once
can be lost on Windows. The connection itself is now the request; the running one
closes it as its answer, and the second one waits for that before quitting.
