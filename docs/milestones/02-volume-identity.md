# Milestone 02: volume identity

Goal: recognise every storage volume (internal disk, external drive, USB key)
reliably, whatever its drive letter or label, and refuse to write on a volume
whose identity is uncertain (D05).

## Principles

- A volume is never identified by its drive letter or its label.
- Identification combines a **manifest** written on the volume and **system
  hints** read from the operating system, and produces a **confidence level**.
- Only a volume recognised with **high confidence** may receive writes.
  Everything else is read-only until a person confirms (D05.8).
- Identification is pure logic: it never touches a disk and is fully tested
  without hardware. Platform code only gathers facts.

## The manifest: `.syncforge/volume.json`

```json
{
  "format": "syncforge.volume",
  "manifest_schema_version": 1,
  "volume_id": "1f0c…",
  "created_at": "2026-12-08T14:00:00Z",
  "application_version": "0.2.0",
  "catalog_id": null,
  "recorded_hints": {"volume_serial": "1A2B-3C4D", "file_system": "exFAT", "capacity_bytes": 31457280000},
  "checksum": "sha256:…"
}
```

- `checksum` is the SHA-256 of the canonical JSON of every other field
  (UTF-8, sorted keys, no spaces).
- Reading a manifest gives one of four results: **valid**, **missing**,
  **corrupted** (unreadable, wrong format, missing field, bad checksum, larger
  than 64 KiB) or **unsupported** (a newer `manifest_schema_version`).
- Writing a manifest is atomic: `volume.json.syncforge-part`, then replace.
- An existing manifest is never overwritten by enrolment.

## System hints

| Hint | Windows source | Used for the decision |
|---|---|---|
| Volume serial number | `GetVolumeInformationW` | yes (changes when the volume is reformatted) |
| File system | `GetVolumeInformationW` | yes |
| Capacity | `GetDiskFreeSpaceExW` | yes |
| Label | `GetVolumeInformationW` | no (display only) |
| Drive letter / mount point | enumeration | no (display only) |
| Volume GUID path | `GetVolumeNameForVolumeMountPointW` | no (specific to one PC) |

Hardware serial numbers are left for later: they are not reliable on many USB
keys and need WMI or device I/O control.

## Identification rules

| Situation | Verdict | Confidence | State | Writes |
|---|---|---|---|---|
| Valid manifest, known volume, hints consistent (a label or letter change is fine) | recognized | high | online | allowed |
| Valid manifest, known volume, serial / file system / capacity differ | hints changed | medium | identification pending | no |
| Same manifest identifier on two connected volumes (clone) | duplicate | low | identity ambiguous | no (both) |
| Valid manifest unknown to this catalog | unknown manifest | medium | identification pending | no |
| Corrupted manifest | corrupted | low | identity ambiguous | no |
| Newer manifest format | unsupported | low | read only | no |
| No manifest, hints match exactly one known volume (manifest deleted) | hints match | medium | identification pending | no |
| No manifest, hints match several known volumes | ambiguous | low | identity ambiguous | no |
| No manifest, no match | new volume | low | identification pending | no (enrolment proposed) |

Known limitation: a sector-by-sector clone plugged in **alone** keeps both the
manifest and the serial number, so it is recognised as the original. It is
detected as soon as both are connected together.

## Work plan

1. Manifest model and codec; identification rules (pure, fully tested).
2. Local file-system adapter (real files under a root folder), run through the
   existing contract tests on macOS and Windows; enrolment service.
3. Windows probe (ctypes: drive list, serial, file system, capacity, drive
   type) and a diagnostic command `syncforge-volumes`, tested on Windows CI.
4. Lab on a real USB key (Windows): enrol, unplug / replug, letter change,
   label change, manifest deleted, manifest corrupted; report and tag
   `v0.2.0-volume-identity`.

## Exit criteria

- Every row of the identification table is covered by an automated test.
- The contract tests pass against the fake and the local adapters.
- The Windows probe runs on the hosted Windows CI.
- The USB key lab is passed and recorded.

## Lab report (2026-12-08)

Windows 11, Python 3.14.8, one blank USB key: `D:`, FAT32, 4.0 GB, serial
`C052-0E64`. The system drive `C:` (NTFS) was probed but never prepared.

| Step | Expected | Observed |
|---|---|---|
| Key never prepared | new volume, writes refused | new volume, writes refused |
| Confirmation typed `yes` (lower case) | nothing written | "Cancelled. Nothing was written." |
| Enrolment with `YES` | manifest written and verified | identity `44319bfd-…` |
| Listing after enrolment | recognized, high, writes allowed | recognized, high, writes allowed |
| Unplugged, plugged into another port (hub) | recognized | recognized |
| Label renamed to `IAMRENAMED` | recognized, new label shown | recognized, new label shown |
| Manifest edited by hand (`FAT32` -> `FAT16`) | corrupted, writes refused | corrupted ("Checksum mismatch."), writes refused |
| Enrolment over the damaged manifest | refused | "Refused: This volume already has a SyncForge manifest." |
| Manifest deleted | hints match, candidate `44319bfd-…`, writes refused | hints match, candidate `44319bfd-…`, writes refused |
| Enrolment again | new identity, recognized | identity `c719eda0-…`, recognized |
| `C:` throughout | never prepared, writes refused | never prepared, writes refused |

The drive letter stayed `D:` during the lab; letter changes are covered by the
automated tests (the letter is never part of the decision).

### Follow-up found by the lab

After a manifest is deleted, the lab can only give the key a **new** identity.
The product must instead offer, after human confirmation, to **restore the
previous identity** (`44319bfd-…` here) so that copies already recorded for that
volume are not orphaned. This belongs to the application layer with the SQLite
catalog (milestone 03). The lab catalog now holds two identities with the same
serial: if the manifest disappears again, identification correctly reports
**ambiguous** instead of guessing.
