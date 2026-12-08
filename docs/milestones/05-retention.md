# Milestone 05: retention and controlled clean-up

Goal: decide which older versions a backup volume keeps, and free space only
under human control (D03). Decisions of the project owner (2026-12-08): D03-a,
D03-b, D03-c.

## Retention rules (D03.2, D03-a)

For each file of a backup set on a volume, its versions are sorted by backup
time. With `age` measured from "now":

| Version | Kept because |
|---|---|
| The current version (copy under the original name) | always (never prunable) |
| A protected version | always (D03-c) |
| `age <= 7 days` | recent: every version is kept |
| `7 days < age <= 30 days` | the **last version of its day** is kept |
| `30 days < age <= 12 months` | the **last version of its week** is kept |
| anything else | **prunable** |

Days and weeks are UTC calendar days and ISO weeks. Durations are settings
(`RetentionPolicy`), defaults above.

## Space levels (D03.7)

Used space: below 70 % normal, from 70 % information, from 85 % warning, from
95 % critical.

## Clean-up (D03.3, D03-b)

1. **Plan**: the prunable copies of the volume, oldest first, with their sizes.
   When a target amount of space is given, the plan stops as soon as enough is
   freed; if all prunable copies are not enough, the plan says so and nothing
   can be freed without breaking the rules: the backup stays refused.
2. **Confirmation**: the plan is shown; nothing is deleted without a typed `YES`.
3. **Execution**: for each copy, the rules are checked again (a version may have
   been protected meanwhile), the file must still be there with the expected
   size, then it is deleted and the deletion is recorded (append-only log).
   Only on a volume recognised with high confidence.
4. **Never**: the current version, a protected version, a copy outside the
   versions folder, or a file the catalog does not know.

## Protection (D03.5, D03-c)

A person marks a version as protected (with an optional note) and can remove
the protection explicitly. Protection is recorded with its date.

## Catalog additions (schema v3)

| Table | Role |
|---|---|
| `protected_versions` | protected version, date, note |
| `copy_deletions` | append-only log of deleted copies: path, size, SHA-256, date, reason |

## Lab commands

`versions <set> <file>`, `protect <set> <file> <n>`, `unprotect <set> <file> <n>`,
`cleanup <drive> [--as-of YYYY-MM-DD] [--free-mb N]`. `--as-of` evaluates the
rules as if today were that date, to try them without waiting months.

## Work plan

1. Retention rules, clean-up plan and space levels (pure domain, unit tests).
2. Schema v3, retention catalog (current and protected flags, deletion log), the
   clean-up engine with its checks at the moment of deleting.
3. Lab commands and their tests; sabotage checks on the rules.
4. Lab on the USB key: several versions, protection, simulated dates, clean-up;
   report and tag `v0.5.0-retention`.

## Not in this milestone

Settings per volume in an interface (milestone 09), automatic clean-up (off by
default, D03-b: never without a person in V1), estimation of the remaining
autonomy and quotas per policy (V1.x, D03.7 and D03.8 light).

## Lab report (2026-12-08)

Windows 11, the backup `TestSauvegarde` of milestone 04 on the USB key `D:`
(FAT32). The lab catalog was upgraded from schema v2 to v3 on the way.

| Step | Observed |
|---|---|
| Third version of `rapport.txt` backed up | copied 1; `Photos/plage.txt` (deleted from the source) still kept |
| `versions` | 3 versions: 1 and 2 `recent`, 3 `current` |
| `cleanup D:` today | drive space shown (0 % used, level normal); nothing to delete |
| `protect … 1` | version 1 `protected` |
| `cleanup D: --as-of 2028-06-01`, `YES` | only version 2 proposed and deleted (11 B); version 1 (protected), the current copy and `plage.txt` stay |
| `unprotect … 1`, then the same clean-up, `YES` | version 1 proposed and deleted |
| Same clean-up again | nothing to delete |
| `versions` | one line: the current version |

The refusal path (an answer other than `YES` changes nothing) was not typed in
this lab; it is covered by the automated lab tests.
