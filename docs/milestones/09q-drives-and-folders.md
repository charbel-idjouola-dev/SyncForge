# Milestone 09 q: external disks (switched off), several folders

Owner's decision D11-e (2026-12-16), before the sorted copies.

## External hard disks: recognised, switched off

Until now SyncForge wrote only on drives Windows calls *removable*. Most external hard
disks are called *fixed*, like the disk of the computer. The probe now asks for the bus
and the number of each fixed disk (`DeviceIoControl`, no administrator right):

- USB, and not the disk Windows runs from: `external`;
- a disk kept in a file (VHD): `virtual`;
- anything else, or any doubt (no answer, a volume on several disks): `fixed`, never written.

External disks stay **refused** until they have been tried on a real one, which the owner
does not have yet. `SYNCFORGE_EXTERNAL_DRIVES` opens them for one process: `usb` (USB
disks) or `test` (USB and virtual disks). Every place that writes goes through
`may_hold_copies`, clean-up and recovery files included. The scheduled task does not have
the variable: it skips these disks.

## Several folders, and folders of the same name

- The assistant takes a list of folders, protected the same way on the same drive. A
  folder chosen twice, or inside another one chosen, is refused.
- The copies must fit **together**; otherwise nothing is written.
- Folders are copied one after the other. One that cannot be protected does not stop the
  others. After a stop, the next ones are not begun and not followed.
- Two folders of the same name: `Photos`, then `Photos (2)`, case ignored as on the drive.
  The same folder protected the same way twice is still refused.

## Known limits

- The lab (command line) still refuses a second folder of the same name.
- Not tried on a real external disk: USB detection, speed, unplugging.

## Tests

745 tests, and one on Windows CI that creates a real virtual disk and backs up to it.
Counter-checks on 2026-12-16: 17 out of 17 caught.
