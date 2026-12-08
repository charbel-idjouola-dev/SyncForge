# Milestone 03: SQLite catalog

Goal: give SyncForge a durable memory of volumes, files, versions, copies and
scans (D04, D06.7, D10.11), and use it to restore the identity of a volume whose
manifest was deleted (follow-up of milestone 02).

## Principles

- **Same content is not the same file** (D04): a SHA-256 is never a key; two
  files with identical content keep two identities.
- **History never depends on a connected drive**: a disconnected volume keeps
  its files, versions and copies in the catalog.
- **A file seen by a scan is not a backed-up copy**: observations and stored
  copies are separate tables.
- **Nothing is overwritten**: scans add observations; a changed file gets a new
  version; volume events are append-only.
- Only the infrastructure layer imports `sqlite3`; the core uses ports.

## Storage

- File: `%LOCALAPPDATA%\SyncForge\catalog.sqlite3` (configurable).
- `PRAGMA journal_mode = WAL`, `synchronous = FULL`, `foreign_keys = ON`.
- Tables are `STRICT`. Identifiers are UUID text, times are UTC microseconds
  since 1970 (integers), SHA-256 is lowercase hexadecimal (64 characters).
- Every write goes through one transaction: all or nothing.

## Schema versions and migrations (D10.11)

- `PRAGMA user_version` holds `catalog_schema_version`.
- Migrations are numbered SQL scripts kept in the code, applied in order, each in
  its own transaction.
- Before migrating a catalog that already holds data, a copy is made with the
  SQLite backup API: `catalog.sqlite3.before-v<N>.bak`.
- A catalog newer than the application is refused (never downgraded).

## Catalog backup (D06.7)

- Copies use the SQLite backup API, never a raw copy of the open file.
- The copy is checked (`PRAGMA integrity_check`) before it is kept.

## Schema v1

| Table | Role |
|---|---|
| `catalog_info` | catalog identifier, creation date, application version |
| `volumes` | known volumes: label, state, recorded hints, enrolment, last seen |
| `volume_events` | append-only history: enrolled, seen, label changed, identity restored |
| `file_identities` | logical files |
| `file_versions` | content states: size, modification time, SHA-256 |
| `stored_copies` | physical copies of a version on a volume (filled from milestone 04) |
| `scans` | one pass over a folder of a volume: status, counters |
| `file_observations` | what a scan saw for one path: size, time, hash, verdict |

## Scanner and hashes (D04.1)

- A scan walks a folder of a recognised volume through the `FileSystem` port.
- For each file: if size and modification time match the previous observation
  of the same path, the previous SHA-256 is **reused**; otherwise it is
  **computed** in blocks. A hash is valid only if the file did not change while
  it was read (size and time checked again after reading).
- Verdicts: new, unchanged, modified, missing (seen before, not now; never a
  deletion), unreadable. A missing file never removes anything.
- Moves and renames: a new path whose SHA-256 matches exactly one missing path
  is reported as a **probable move**, linked to the same file identity only
  when unambiguous; otherwise new and missing are kept separate (D04.3).
- An interrupted scan stays `interrupted`; its observations are kept but it is
  never used as the reference for the next scan.

## Identity restoration (follow-up of milestone 02)

When a volume without manifest matches exactly one known volume (`hints_match`),
a person may confirm; SyncForge then writes a manifest carrying the **previous**
identity, reads it back, and records an `identity_restored` event.

## Work plan

1. Connection, migrations, schema v1, catalog backup.
2. Volume repository (enrol, seen, label, events, restore) and the lab moved from
   its JSON file to the catalog.
3. Scanner and hashing, file identities, versions and observations.
4. Lab on the USB key: enrol, scan, modify, rescan, delete manifest, restore
   identity; report and tag `v0.3.0-catalog`.

## Exit criteria

- Migrations are tested from an empty file and refuse a newer catalog.
- A failed transaction leaves the catalog unchanged (tested).
- The scanner reuses hashes, detects changes during hashing, and never turns a
  missing file into a deletion (tested).
- The USB key lab is passed and recorded.

## Lab report (2026-12-08)

Windows 11, the USB key of milestone 02 (`D:`, FAT32, 4.0 GB, serial
`C052-0E64`, manifest `c719eda0-…`), with a new, empty lab catalog. The key
also held four screenshots, only read.

| Step | Observed |
|---|---|
| Key unknown to the new catalog | `unknown_manifest`, identity `c719eda0-…`, writes refused |
| Adoption (`YES`) | adopted, nothing written on the key |
| First scan | completed, 8 new files, 924,714 bytes hashed |
| Second scan, nothing changed | 8 unchanged, 0 bytes hashed, 8 hashes reused |
| `notes.txt` rewritten, `vacances.txt` moved to the root | `notes.txt` modified, `vacances.txt` moved (from `Photos/vacances.txt`), 29 bytes hashed |
| `vacances.txt` deleted | reported missing, history kept |
| Manifest deleted | `hints_match`, candidate `c719eda0-…` |
| Restoration (`YES`) | identity `c719eda0-…` given back, `recognized` |
| History | `enrolled`, then `identity_restored` |
| Scan after restoration | 7 unchanged, `vacances.txt` still missing: nothing forgotten |

### Fix made after the lab

The first scan included `System Volume Information`, a folder Windows creates
on every volume. Scans now skip `System Volume Information`, `$RECYCLE.BIN` and
`RECYCLER` at the root of a volume, and files seen there earlier are not
reported as missing.
