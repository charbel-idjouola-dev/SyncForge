# Architecture overview

SyncForge is organised in layers. Each layer may only depend on the layers above
it in this list, and `tests/unit/test_architecture.py` enforces the rules on the
source code.

| Layer | Package | Depends on | Role |
|---|---|---|---|
| Domain | `syncforge.domain` | nothing | Identifiers, logical paths, entities, states, domain errors |
| Application | `syncforge.application` | domain | Application errors, task management, contracts (ports) |
| Engines | `syncforge.engines` | domain, application | Backup, synchronization, restoration, integrity (from J04) |
| Infrastructure | `syncforge.infrastructure` | all of the above | Platform adapters, SQLite catalog, test doubles |
| Interfaces | `syncforge.interfaces` | all of the above | Desktop application (PySide6) and command line |

The domain, application and engines layers never import Qt, SQLite, Windows APIs,
`os` or `shutil`: the core runs and is tested on any operating system without a
physical disk.

## Key concepts (milestone 01)

- **Typed identifiers** (`domain/identifiers.py`): `FileId`, `VolumeId`, `TaskId`...
  are distinct types, so they cannot be mixed up.
- **Logical paths** (`domain/paths.py`): always relative to a volume root and
  written with `/`. Absolute paths, `..`, backslashes and null characters are refused.
- **File, version, stored copy** (`domain/entities.py`): a logical file, one of its
  content states, and one physical copy of that state on a volume are three
  separate notions.
- **Errors** (`application/errors.py`): every failure has a stable code and a
  `recoverable` flag. Adapters translate technical exceptions and keep the
  original cause (`raise ... from`).
- **Tasks** (`application/tasks/`): a checked state machine.

  ```
  CREATED ──start──> RUNNING ──succeed / fail──> SUCCEEDED / FAILED
     │                  │
     │ cancel           │ cancel requested
     v                  v
  CANCELLED <──confirm── CANCELLING ──work already done──> SUCCEEDED / FAILED
  ```

  Terminal states never change. A requested cancellation is not a confirmed one.
- **Ports** (`application/ports/`): `FileSystem`, `VolumeAdapter` and the four
  engine contracts. Everything outside the core is plugged in through them.
- **Fake volume** (`infrastructure/testing/fake_volume.py`): an in-memory
  `VolumeAdapter` that simulates an unplugged drive, a read-only drive, a full
  drive, a failed read or write and a corrupted read. A refused or interrupted
  operation never leaves a partial change. For automated tests only.

## Contract tests

`tests/contracts/test_filesystem_contract.py` only uses the `VolumeAdapter`
contract. The same suite will run against the real Windows adapters (milestone 02)
by adding them to the `volume` fixture.
