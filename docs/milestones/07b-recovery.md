# Milestone 07 b: recovery without SyncForge, and deleted files of a mirror

Goal: keep the promise of D08.5, **backups are never prisoners of the software**,
and bring back files a mirror sent to its trash.

## Recovery files on every drive (D08.5)

After every run that writes on a drive (backup, mirror, clean-up), SyncForge
refreshes `.syncforge/recovery/` on that drive:

| File | Content |
|---|---|
| `README.txt` | how to recover by hand with a file explorer, and with the tool |
| `recovery-manifest.json` | every backup and mirror of the drive: logical path of each file, each copy on the drive (current, older version, trash) with SHA-256, size and date |
| `recover.py` | a stand-alone tool (Python standard library only, no SyncForge, no catalog) |

Files are written to a temporary name and renamed: a crash leaves the previous
version in place. A drive can be read with nothing but a file explorer (D08-b);
the manifest adds what names alone cannot say (original names of versions,
fingerprints, deleted files).

## The stand-alone tool

```
python recover.py list
python recover.py verify
python recover.py extract "<backup>" <empty folder> [--at YYYY-MM-DD] [--with-deleted]
```

- `list`: backups and mirrors of the drive, with their file counts.
- `verify`: reads every copy and checks its SHA-256 (missing / damaged reported).
- `extract`: copies the files of one backup into a folder, each checked against
  its SHA-256, never overwriting an existing file and never writing on the drive.
  `--at` takes, for each file, the last version backed up on or before that day
  (UTC): the state of the folder at that date. `--with-deleted` adds files a mirror
  sent to its trash (a versioned backup keeps deleted files as current copies).

## Deleted files of a mirror

`restore-files "<mirror>" --deleted [<path>]` restores files that went to the
trash, with the same preview, verification and protection as milestone 07.

## Not in this milestone

Rebuilding a catalog from the manifest on a new installation (milestone 11,
distribution) and named restore points (D08.9, with the interface, milestone 09:
`--at` already gives the state at a date).
