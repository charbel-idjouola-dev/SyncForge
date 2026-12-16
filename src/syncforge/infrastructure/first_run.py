"""First-run assistant: choose a folder and a drive, simulate, then protect (D09.1).

The protections of the lab apply: SyncForge writes only on a removable drive that
is writable and recognised with certainty (or new, which it then prepares); the
source folder is only read; nothing is written before the person confirms; the
names and places are those of the lab.
"""

import os
import sqlite3
from collections.abc import Callable, Generator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

import syncforge
from syncforge.application.errors import SyncForgeError
from syncforge.application.first_run import (
    Batch,
    DriveOption,
    DriveState,
    Progress,
    Simulation,
    Started,
    StopRequest,
    all_fit,
    numbered,
    place_on_drive,
    protection_name,
)
from syncforge.application.ports.filesystem import FileSystem
from syncforge.application.ports.volumes import DriveType, ProbedVolume, VolumeProbe
from syncforge.application.volumes.enrollment import enroll_volume
from syncforge.domain.enums import (
    BackupItemStatus,
    FileKind,
    IdentificationVerdict,
    SetPolicy,
    SyncAction,
)
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.paths import ROOT, RelativePath
from syncforge.domain.volumes import Identification
from syncforge.engines.backup import BackupEngine
from syncforge.engines.scanner import is_excluded
from syncforge.engines.two_way import TwoWaySync
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import catalog_id, open_catalog
from syncforge.infrastructure.catalog.sync import SqliteSyncCatalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.exclusions import ExcludingFolder
from syncforge.infrastructure.platform.common.connected import (
    adapter_for,
    identify_connected,
    refresh_recovery_files,
)
from syncforge.infrastructure.platform.common.external_drives import may_hold_copies
from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter


class NotPossible(SyncForgeError):
    pass


@dataclass(frozen=True, slots=True)
class Choice:
    folder: Path
    mount_point: str
    policy: SetPolicy


@dataclass(frozen=True, slots=True)
class _Count:
    files: int
    size: int
    unreadable: tuple[str, ...]


class CountedFolder(ExcludingFolder):
    """A folder whose reads are counted, to show the progress of a copy."""

    def __init__(
        self,
        root: Path,
        *,
        label: str,
        progress: Progress,
        side: str,
        rules: Sequence[str] = (),
    ) -> None:
        super().__init__(root, new_volume_id(), label=label, rules=rules)
        self._progress = progress
        self._side = side

    def open_read(self, path: RelativePath) -> AbstractContextManager[BinaryIO]:
        self._progress.saw(f"{self._side}:{path}")
        return super().open_read(path)


def _key(folder: Path) -> str:
    return os.path.normcase(os.path.normpath(folder))


def _same_folder(one: Path, other: Path) -> bool:
    return _key(one) == _key(other)


def _inside(inner: Path, outer: Path) -> bool:
    return Path(_key(inner)).is_relative_to(Path(_key(outer)))


def _count(fs: FileSystem, folder: RelativePath = ROOT) -> _Count:
    files, size, unreadable = 0, 0, list[str]()

    def walk(where: RelativePath) -> None:
        nonlocal files, size
        try:
            entries = fs.list_directory(where)
        except SyncForgeError as error:
            if where == folder:
                raise
            unreadable.append(f"{where}: {error.message}")
            return
        for entry in entries:
            if is_excluded(entry.path):
                continue
            if entry.kind is FileKind.DIRECTORY:
                walk(entry.path)
            else:
                files += 1
                size += entry.size_bytes

    walk(folder)
    return _Count(files, size, tuple(unreadable))


class FirstRun:
    def __init__(
        self,
        catalog_path: Path,
        probe: VolumeProbe,
        *,
        pc_store: Path,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._catalog_path = catalog_path
        self._probe = probe
        self._pc_store = pc_store
        self._clock = clock

    @contextmanager
    def _db(self) -> Generator[sqlite3.Connection]:
        db = open_catalog(self._catalog_path, application_version=syncforge.__version__)
        try:
            yield db
        finally:
            db.close()

    # ----- What exists ------------------------------------------------------------------

    def nothing_protected(self) -> bool:
        with self._db() as db:
            return (
                not SqliteBackupCatalog(db).list_sets() and not SqliteSyncCatalog(db).list_pairs()
            )

    def drives(self) -> list[DriveOption]:
        """The drives connected now and whether SyncForge may use them. Reads only."""
        with self._db() as db:
            found = self._identified(db)
        return [self._option(probed, result) for probed, result in found]

    def _identified(self, db: sqlite3.Connection) -> list[tuple[ProbedVolume, Identification]]:
        return identify_connected(self._probe, SqliteVolumeRegistry(db).known_volumes())

    @staticmethod
    def _option(probed: ProbedVolume, result: Identification) -> DriveOption:
        if not may_hold_copies(probed):
            external = probed.drive_type is DriveType.EXTERNAL
            state = DriveState.EXTERNAL_OFF if external else DriveState.NOT_REMOVABLE
        elif probed.read_only:
            state = DriveState.READ_ONLY
        elif result.writes_allowed and result.volume_id is not None:
            state = DriveState.READY
        elif result.verdict is IdentificationVerdict.NEW_VOLUME:
            state = DriveState.NEW
        else:
            state = DriveState.UNCERTAIN
        free: int | None = None
        if state in (DriveState.READY, DriveState.NEW):
            try:
                free = adapter_for(probed).free_bytes
            except SyncForgeError:
                free = None
        return DriveOption(probed.mount_point, probed.label or "", state, free)

    # ----- Checks -------------------------------------------------------------------------

    @staticmethod
    def check_folder(folder: Path) -> Path:
        """A folder of the computer that exists, not a whole disk."""
        if not folder.is_dir():
            raise NotPossible("Ce dossier n'existe pas.")
        resolved = folder.resolve()
        if resolved.parent == resolved or not resolved.name:
            raise NotPossible("Choisissez un dossier, pas un disque entier.")
        return resolved

    def check_folders(self, folders: Sequence[Path]) -> None:
        """Every folder usable, none chosen twice or inside another one chosen."""
        if not folders:
            raise NotPossible("Choisissez au moins un dossier.")
        resolved = [self.check_folder(folder) for folder in folders]
        for index, one in enumerate(resolved):
            for other in resolved[index + 1 :]:
                if _same_folder(one, other):
                    raise NotPossible(f"« {one} » est choisi deux fois.")
                for inner, outer in ((one, other), (other, one)):
                    if _inside(inner, outer):
                        raise NotPossible(
                            f"« {inner} » est déjà dans « {outer} » : retirez l'un des deux."
                        )

    def name_for(self, folder: Path, policy: SetPolicy) -> str:
        """The name the protection will have; refuses a folder already protected so."""
        return protection_name(self._label_for(folder, policy), policy)

    def _label_for(self, folder: Path, policy: SetPolicy, reserved: Sequence[str] = ()) -> str:
        """``Photos``, or ``Photos (2)`` when another folder has the name (D11-e).

        The case is ignored, as on the drive: ``photos`` and ``Photos`` would share
        one folder there. ``reserved`` holds the names given earlier in the same batch.
        """
        resolved = self.check_folder(folder)
        with self._db() as db:
            known = [
                (s.name, s.source_root, s.policy, str(s.destination_root))
                for s in SqliteBackupCatalog(db).list_sets()
            ] + [
                (p.name, p.pc_root, SetPolicy.TWO_WAY, str(p.key_root))
                for p in SqliteSyncCatalog(db).list_pairs()
            ]
        for name, source, existing, _ in known:
            if existing is policy and _same_folder(Path(source), resolved):
                raise NotPossible(f"« {name} » existe déjà : ce dossier est déjà protégé ainsi.")
        taken = {name.casefold() for name, *_ in known} | {r.casefold() for r in reserved}
        places = {place.casefold() for *_, place in known}
        number = 1
        while True:
            label = numbered(resolved.name, number)
            if (
                protection_name(label, policy).casefold() not in taken
                and str(place_on_drive(label, policy)).casefold() not in places
            ):
                return label
            number += 1

    def _drive(
        self, db: sqlite3.Connection, mount_point: str
    ) -> tuple[ProbedVolume, Identification, DriveOption]:
        for probed, result in self._identified(db):
            if probed.mount_point == mount_point:
                option = self._option(probed, result)
                if not option.usable:
                    raise NotPossible("SyncForge ne peut pas écrire sur cette clé.")
                return probed, result, option
        raise NotPossible("La clé n'est plus branchée.")

    @staticmethod
    def _not_on_drive(folder: Path, probed: ProbedVolume) -> None:
        if folder.resolve().is_relative_to(Path(probed.mount_point).resolve()):
            raise NotPossible(
                "Le dossier est sur la clé elle-même : choisissez un dossier de l'ordinateur."
            )

    # ----- Simulation (writes nothing) -------------------------------------------------

    def simulate_all(self, choices: Sequence[Choice]) -> tuple[Simulation, ...]:
        """One simulation per folder, with the names they will have together."""
        self.check_folders([c.folder for c in choices])
        simulations: list[Simulation] = []
        for choice in choices:
            simulations.append(self.simulate(choice, [s.name for s in simulations]))
        return tuple(simulations)

    def simulate(self, choice: Choice, reserved: Sequence[str] = ()) -> Simulation:
        label = self._label_for(choice.folder, choice.policy, reserved)
        name = protection_name(label, choice.policy)
        folder = choice.folder.resolve()
        with self._db() as db:
            probed, _, option = self._drive(db, choice.mount_point)
        self._not_on_drive(folder, probed)
        counted = _count(LocalVolumeAdapter(folder, new_volume_id(), label=folder.name))
        place = place_on_drive(label, choice.policy)
        from_drive = 0
        key = adapter_for(probed)
        if choice.policy is SetPolicy.TWO_WAY:
            try:
                if key.stat(place).kind is FileKind.DIRECTORY:
                    from_drive = _count(key, place).files
            except SyncForgeError:
                from_drive = 0
        return Simulation(
            name=name,
            policy=choice.policy,
            destination=str(Path(probed.mount_point) / Path(*place.parts)),
            files=counted.files,
            bytes_to_copy=counted.size,
            unreadable=counted.unreadable,
            free_bytes=option.free_bytes or 0,
            prepare_drive=option.state is DriveState.NEW,
            from_drive=from_drive,
        )

    # ----- The first copy -----------------------------------------------------------------

    def start_all(self, choices: Sequence[Choice], progress: Progress, stop: StopRequest) -> Batch:
        """Protect the folders one after the other, the same way on the same drive.

        Nothing is written unless all of them fit. A folder that cannot be protected
        does not stop the others; after a stop, the next ones are not begun.
        """
        simulations = self.simulate_all(choices)
        if not all_fit(simulations):
            raise NotPossible("Pas assez de place sur la clé.")
        progress.total = sum(s.total_steps for s in simulations)
        started: list[Started] = []
        refused: list[tuple[str, str]] = []
        skipped: list[str] = []
        for index, (choice, simulation) in enumerate(zip(choices, simulations, strict=True)):
            if index and stop.is_cancellation_requested:
                skipped.append(simulation.name)
                continue
            others = [s.name for s in simulations if s is not simulation]
            try:
                started.append(self._start(choice, progress, stop, others))
            except SyncForgeError as error:
                refused.append((simulation.name, error.message))
        return Batch(tuple(started), tuple(refused), tuple(skipped))

    def start(self, choice: Choice, progress: Progress, stop: StopRequest) -> Started:
        """Prepare the drive if new, record the protection and run its first copy."""
        progress.total = self.simulate(choice).total_steps
        return self._start(choice, progress, stop)

    def _start(
        self,
        choice: Choice,
        progress: Progress,
        stop: StopRequest,
        reserved: Sequence[str] = (),
    ) -> Started:
        label = self._label_for(choice.folder, choice.policy, reserved)
        name = protection_name(label, choice.policy)
        folder = choice.folder.resolve()
        with self._db() as db:
            probed, result, option = self._drive(db, choice.mount_point)
            self._not_on_drive(folder, probed)
            simulation = self.simulate(choice, reserved)
            if not simulation.enough_space:
                raise NotPossible("Pas assez de place sur la clé.")
            if option.state is DriveState.NEW:
                probed, result = self._prepare(db, probed)
            if result.volume_id is None or not result.writes_allowed:
                raise NotPossible("La clé n'est pas reconnue avec certitude.")
            place = place_on_drive(label, choice.policy)
            if choice.policy is SetPolicy.TWO_WAY:
                started = self._first_sync(db, name, folder, probed, result, place, progress, stop)
            else:
                started = self._first_backup(
                    db, name, folder, probed, result, place, choice.policy, progress, stop
                )
            problem = refresh_recovery_files(db, probed, result.volume_id, self._clock())
        return Started(
            name=started.name,
            policy=started.policy,
            destination=simulation.destination,
            status=started.status,
            copied=started.copied,
            bytes_copied=started.bytes_copied,
            failed=started.failed,
            note=started.note,
            recovery_problem=problem,
            to_computer=started.to_computer,
        )

    def _prepare(
        self, db: sqlite3.Connection, probed: ProbedVolume
    ) -> tuple[ProbedVolume, Identification]:
        manifest = enroll_volume(
            adapter_for(probed),
            probed.hints,
            now=self._clock,
            application_version=syncforge.__version__,
            catalog_id=catalog_id(db),
        )
        SqliteVolumeRegistry(db).enrol(
            manifest.volume_id,
            label=probed.label or "",
            hints=probed.hints,
            mount_point=probed.mount_point,
            at=manifest.created_at,
        )
        for again, result in self._identified(db):
            if again.mount_point == probed.mount_point and result.writes_allowed:
                return again, result
        raise NotPossible("La clé vient d'être préparée mais n'est pas reconnue.")

    def _first_backup(
        self,
        db: sqlite3.Connection,
        name: str,
        folder: Path,
        probed: ProbedVolume,
        result: Identification,
        place: RelativePath,
        policy: SetPolicy,
        progress: Progress,
        stop: StopRequest,
    ) -> Started:
        assert result.volume_id is not None
        catalog = SqliteBackupCatalog(db)
        backup_set = catalog.create_set(
            name,
            source_root=str(folder),
            destination_volume_id=result.volume_id,
            destination_root=place,
            at=self._clock(),
            policy=policy,
        )
        report = BackupEngine(
            catalog,
            clock=self._clock,
            file_system_name=probed.hints.file_system,
            cancellation=stop,
        ).run(
            backup_set,
            CountedFolder(folder, label=folder.name, progress=progress, side=f"{name}/pc"),
            adapter_for(probed),
            result,
        )
        failed = tuple(
            str(i.path)
            for i in report.items
            if i.status in (BackupItemStatus.ERROR, BackupItemStatus.UNSTABLE)
        )
        return Started(
            name=name,
            policy=policy,
            destination="",
            status=str(report.status),
            copied=report.count(BackupItemStatus.COPIED),
            bytes_copied=report.bytes_copied,
            failed=failed,
            note=report.note,
            recovery_problem=None,
        )

    def _first_sync(
        self,
        db: sqlite3.Connection,
        name: str,
        folder: Path,
        probed: ProbedVolume,
        result: Identification,
        place: RelativePath,
        progress: Progress,
        stop: StopRequest,
    ) -> Started:
        assert result.volume_id is not None
        catalog = SqliteSyncCatalog(db)
        if SqliteBackupCatalog(db).find_set(name) is not None:
            raise NotPossible(f"Le nom « {name} » est déjà pris par une sauvegarde.")
        pair = catalog.create_pair(
            name, pc_root=str(folder), volume_id=result.volume_id, key_root=place, at=self._clock()
        )
        engine = TwoWaySync(catalog, clock=self._clock, cancellation=stop)
        pc = CountedFolder(folder, label=name, progress=progress, side=f"{name}/pc")
        key = CountedFolder(
            Path(probed.mount_point), label=name, progress=progress, side=f"{name}/key"
        )
        plan = engine.plan(
            pair, LocalVolumeAdapter(folder, new_volume_id(), label=name), adapter_for(probed)
        )
        self._pc_store.mkdir(parents=True, exist_ok=True)
        report = engine.run(
            pair,
            plan,
            pc=pc,
            key=key,
            pc_store=LocalVolumeAdapter(self._pc_store, new_volume_id(), label="SyncForge"),
            identification=result,
            apply_deletions=False,
        )
        if report.cancelled:
            status = "cancelled"
        elif report.failed:
            status = "partial"
        else:
            status = "completed"
        return Started(
            name=name,
            policy=SetPolicy.TWO_WAY,
            destination="",
            status=status,
            copied=report.count(SyncAction.TO_KEY),
            bytes_copied=report.bytes_copied,
            failed=tuple(str(i.path) for i in report.failed),
            note=None,
            recovery_problem=None,
            to_computer=report.count(SyncAction.TO_PC),
        )
