# Milestone 04: backup engine

Goal: copy the files of a source folder to a recognised destination volume as a
**versioned backup** (D02.7, D03.1, D06, D08-b), never losing a valid copy.

## The engine contract (D06)

- A copy is valid only after the destination was **read back** and its SHA-256
  matches the SHA-256 computed while reading the source.
- A previous valid copy is **never destroyed** by a new copy: it is moved to the
  versions folder before the new copy takes its place, and never deleted.
- A file deleted from the source keeps its copies (D02.1): it is reported, never
  removed from the destination.
- A source file that changes during the copy produces **no version** (D06.9).
- One file failing does not stop the others (D06.8); the operation is then
  **partial** and lists the files without a valid copy.
- Writes happen only on a volume identified with **high confidence** (D05.8).
- A cancelled backup stops between two files and leaves no partial file.

## Layout on the destination (D08-b, D08-c)

```
<volume>/SyncForge Backups/<backup name>/
    Docs/report.pdf                                   latest version, original name
    SyncForge Versions/Docs/report.syncforge-v20261208-153000.pdf   older version
```

- The latest version keeps the original name and folder: readable without SyncForge.
- Older versions go to `SyncForge Versions/`, mirroring the source folders, named
  `name.syncforge-vYYYYMMDD-HHMMSS.ext` (UTC time of that version's backup; a
  `-2`, `-3`... suffix is added if the name is taken).
- Temporary files end with `.syncforge-part`; any left by a crash are removed at
  the start of the next run (they were never validated).

## Copy protocol for one file (D06.1)

1. **Decide**: if the catalog already holds an available copy of this path with
   the same size and modification time as the source, the file is **unchanged**
   and nothing is copied.
2. **Check**: the file fits the destination file system (FAT32: under 4 GiB) and
   the destination keeps a free-space reserve after the copy (D03.3: otherwise
   the backup stops and says so).
3. **Copy** the source into `<name>.syncforge-part`, computing SHA-256 on the fly.
4. **Stability**: the source size and modification time are read again; if they
   changed, the temporary file is removed and the file is reported unstable.
5. **Verify**: the temporary file is read back and its SHA-256 compared.
6. **Keep the old copy**: if a previous copy is at the final path, it is moved to
   the versions folder (or, if the content is identical, kept as is).
7. **Install**: the temporary file is renamed to the final name.
8. **Record** in the catalog, in one transaction: version (new if the SHA-256
   differs from the latest one), stored copy, and the new place of the old copy.

A file already at the final path that the catalog does not know is never
overwritten: identical content is adopted, different content is moved to the
versions folder first.

## Catalog additions (schema v2)

| Table | Role |
|---|---|
| `backup_sets` | name, source folder, destination volume and folder |
| `backup_files` | for each set, source path -> file identity |
| `operations` | one run: kind, status (running, completed, partial, failed, cancelled), counters |
| `operation_items` | per file: status (copied, unchanged, unstable, error, skipped, kept) and reason |

## Work plan

1. Schema v2 and the backup catalog.
2. Backup engine with the copy protocol, versions folder and per-file errors.
3. Fault injection tests (write failure, corrupted read-back, source changing,
   full disk, cancellation, crash leftovers) and the lab command `backup`.
4. Lab on the USB key: first backup, unchanged run, modified file (old version
   kept), deleted source file (copy kept); report and tag `v0.4.0-backup`.

## Not in this milestone

Retention and clean-up (milestone 05), synchronisation and mirror policies
(milestone 06), restoration (milestone 07), scheduling (milestone 08), file
name transformations for incompatible names (D06.6, reported as errors for now).

## Lab report (2026-12-08)

Windows 11, source `C:\Users\…\Desktop\TestSauvegarde` (NTFS), destination the
USB key `D:` (FAT32, recognised as `c719eda0-…`). The lab catalog was upgraded
from schema v1 to v2 on the way, with its automatic backup.

| Step | Observed |
|---|---|
| Key recognised before any write | `recognized`, high confidence |
| First backup (`YES` once) | completed, 2 copied, 27 bytes, files readable in Explorer under their own names |
| Second run, nothing changed | completed, 2 unchanged, 0 bytes copied |
| `rapport.txt` changed to "version 2" | completed, 1 copied, 1 unchanged, 11 bytes |
| Destination content | `rapport.txt` (version 2), `Photos/plage.txt`, `SyncForge Versions/rapport.syncforge-v20261208-172125.txt` containing "version 1" |
| `Photos/plage.txt` deleted from the source | completed, `kept`: "Missing from the source; the copy is kept." |

The time in version names is UTC (17:21 UTC = 18:21 in Benin), as decided in
D08-c; the future interface will show local times.
