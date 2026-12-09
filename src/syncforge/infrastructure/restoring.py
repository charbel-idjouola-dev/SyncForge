"""Restoring from the application: list, plan, then restore (D08.6 to D08.8, D09.3).

Same protections as the lab's ``restore-files``:

- copies are read only from a drive recognised with certainty;
- every copy is checked against its fingerprint before it counts as restored;
- a file about to be replaced is first set aside in the protection folder;
- nothing is written when the destination lacks space;
- the destination is never on the backup drive itself.

A destination folder is created only when the person confirmed it (a new folder
beside the original); the original folder is never recreated silently.
Each call opens its own catalog connection, so that it can run in a worker thread.
"""

import sqlite3
import tempfile
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import syncforge
from syncforge.application.errors import SyncForgeError
from syncforge.application.ports.volumes import ProbedVolume, VolumeProbe
from syncforge.application.restore import BackupChoice, RestorableFile, new_folder_name
from syncforge.domain.backups import BackupSet
from syncforge.domain.enums import RestoreAction, RestoreItemStatus
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.restores import RestorePlan, RestoreRequest
from syncforge.domain.volumes import Identification
from syncforge.engines.restore import RestoreEngine, plan_restore
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import open_catalog
from syncforge.infrastructure.catalog.recovery import SqliteRecoveryReader
from syncforge.infrastructure.catalog.restores import SqliteRestoreLog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.platform.common.connected import adapter_for, identify_connected
from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter


class NotPossible(SyncForgeError):
    """A restore refused before anything was written."""


@dataclass(frozen=True, slots=True)
class Prepared:
    """A plan shown to the person before anything is written."""

    backup: str
    destination: Path
    create_destination: bool
    """The destination is a new folder, created only on confirmation."""
    original_place: bool
    plan: RestorePlan

    def count(self, action: RestoreAction) -> int:
        return self.plan.count(action)

    @property
    def to_write(self) -> int:
        return self.count(RestoreAction.CREATE) + self.count(RestoreAction.REPLACE)


@dataclass(frozen=True, slots=True)
class Restored:
    done: bool
    restored: int
    identical: int
    problems: tuple[tuple[str, str], ...]
    """(file, reason) of every file not restored."""
    bytes_written: int
    destination: Path
    protection_folder: Path | None
    """Where the replaced files were set aside, if any."""
    note: str | None


class Restorer:
    def __init__(
        self,
        catalog_path: Path,
        probe: VolumeProbe,
        *,
        protection_root: Path,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._catalog_path = catalog_path
        self._probe = probe
        self._protection_root = protection_root
        self._clock = clock

    @contextmanager
    def _db(self) -> Generator[sqlite3.Connection]:
        db = open_catalog(self._catalog_path, application_version=syncforge.__version__)
        try:
            yield db
        finally:
            db.close()

    def _drive(
        self, db: sqlite3.Connection, backup_set: BackupSet
    ) -> tuple[ProbedVolume, Identification] | None:
        known = SqliteVolumeRegistry(db).known_volumes()
        for probed, result in identify_connected(self._probe, known):
            if result.writes_allowed and result.volume_id == backup_set.destination_volume_id:
                return probed, result
        return None

    @staticmethod
    def _set(db: sqlite3.Connection, name: str) -> BackupSet:
        backup_set = SqliteBackupCatalog(db).find_set(name)
        if backup_set is None:
            raise NotPossible(f"No backup named {name!r}.")
        return backup_set

    # ----- Reading ------------------------------------------------------------------------

    def backups(self) -> list[BackupChoice]:
        with self._db() as db:
            registry = SqliteVolumeRegistry(db)
            choices: list[BackupChoice] = []
            for backup_set in SqliteBackupCatalog(db).list_sets():
                record = registry.get(backup_set.destination_volume_id)
                choices.append(
                    BackupChoice(
                        backup_set.name,
                        backup_set.policy,
                        backup_set.source_root,
                        "?" if record is None else record.label,
                        self._drive(db, backup_set) is not None,
                    )
                )
        return sorted(choices, key=lambda c: c.name.casefold())

    def files(self, name: str) -> list[RestorableFile]:
        """Every file the catalog knows in this backup. Reads the catalog only, plus
        whether each file is still in the original folder."""
        with self._db() as db:
            backup_set = self._set(db, name)
            recovery = SqliteRecoveryReader(db).read_set(backup_set)
            tracked = SqliteBackupCatalog(db).tracked_files(backup_set.id)
        source = Path(backup_set.source_root)
        found = {f.path: f.copies for f in recovery.files}
        paths = set(found) | set(tracked)
        return [
            RestorableFile(path, (source / path).is_file(), found.get(path, ()))
            for path in sorted(paths, key=str)
        ]

    def default_destination(self, name: str) -> Path:
        with self._db() as db:
            source = Path(self._set(db, name).source_root)
        day = self._clock().astimezone().date()
        folder = new_folder_name(source.name, day, lambda n: (source.parent / n).exists())
        return source.parent / folder

    # ----- Planning and restoring ---------------------------------------------------------

    def prepare(
        self,
        name: str,
        requests: Sequence[RestoreRequest],
        destination: Path | None,
    ) -> Prepared:
        """Plan only (reads the drive and the destination). ``None`` = the original place."""
        if not requests:
            raise NotPossible("Nothing chosen.")
        with self._db() as db:
            backup_set = self._set(db, name)
            found = self._drive(db, backup_set)
        if found is None:
            raise NotPossible(f"Connect the drive of {name!r}: its copies are needed.")
        probed, _ = found
        original = Path(backup_set.source_root)
        target_root = original if destination is None else destination
        create = False
        if not target_root.is_dir():
            if destination is None:
                raise NotPossible(
                    f"The original folder {original} no longer exists. It is never recreated"
                    " silently: restore into a new folder."
                )
            if target_root.exists() or not target_root.parent.is_dir():
                raise NotPossible(f"{target_root} cannot be used as a destination folder.")
            create = True
        drive_root = Path(probed.mount_point).resolve()
        if target_root.resolve().is_relative_to(drive_root):
            raise NotPossible("The destination is on the backup drive itself.")
        anchor = target_root if not create else target_root.parent
        free = LocalVolumeAdapter(anchor, new_volume_id(), label=anchor.name).free_bytes
        if create:
            # A folder that does not exist yet holds nothing: plan against an empty one.
            with tempfile.TemporaryDirectory() as empty:
                target = LocalVolumeAdapter(Path(empty), new_volume_id(), label="new")
                plan = plan_restore(requests, adapter_for(probed), target, free_bytes=free)
        else:
            target = LocalVolumeAdapter(target_root, new_volume_id(), label=target_root.name)
            plan = plan_restore(requests, adapter_for(probed), target, free_bytes=free)
        return Prepared(name, target_root, create, destination is None, plan)

    def restore(self, prepared: Prepared) -> Restored:
        """Carry out a plan the person confirmed."""
        if not prepared.plan.enough_space:
            raise NotPossible("Not enough free space at the destination: nothing was restored.")
        if prepared.to_write == 0:
            raise NotPossible("Nothing to restore: every file is already identical or blocked.")
        with self._db() as db:
            backup_set = self._set(db, prepared.backup)
            found = self._drive(db, backup_set)
            if found is None:
                raise NotPossible("The drive is not connected any more: nothing was restored.")
            probed, result = found
            if prepared.create_destination:
                prepared.destination.mkdir(exist_ok=False)
            target = LocalVolumeAdapter(
                prepared.destination, new_volume_id(), label=prepared.destination.name
            )
            protection = protection_folder = None
            if prepared.count(RestoreAction.REPLACE):
                stamp = self._clock().astimezone(UTC).strftime("%Y%m%d-%H%M%S")
                protection_folder = self._protection_root / stamp / backup_set.name
                protection_folder.mkdir(parents=True, exist_ok=False)
                protection = LocalVolumeAdapter(
                    protection_folder, new_volume_id(), label="protection"
                )
            report = RestoreEngine(SqliteRestoreLog(db), clock=self._clock).run(
                prepared.plan,
                drive=adapter_for(probed),
                drive_volume_id=backup_set.destination_volume_id,
                identification=result,
                target=target,
                protection=protection,
                set_id=backup_set.id,
            )
        S = RestoreItemStatus
        problems = tuple(
            (str(item.target), item.reason or str(item.status))
            for item in report.items
            if item.status not in (S.RESTORED, S.IDENTICAL)
        )
        kept = protection_folder if any(i.protection for i in report.items) else None
        return Restored(
            done=report.status == "completed",
            restored=report.count(S.RESTORED),
            identical=report.count(S.IDENTICAL),
            problems=problems,
            bytes_written=report.bytes_written,
            destination=prepared.destination,
            protection_folder=kept,
            note=report.note,
        )
