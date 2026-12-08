"""Volume lab: try identification and the catalog on real drives (Windows).

Usage::

    uv run python -m syncforge.interfaces.cli.lab list
    uv run python -m syncforge.interfaces.cli.lab enroll E:
    uv run python -m syncforge.interfaces.cli.lab adopt E:
    uv run python -m syncforge.interfaces.cli.lab restore E:
    uv run python -m syncforge.interfaces.cli.lab history E:
    uv run python -m syncforge.interfaces.cli.lab scan E:
    uv run python -m syncforge.interfaces.cli.lab backup C:\\Users\\me\\Documents E:
    uv run python -m syncforge.interfaces.cli.lab mirror C:\\Users\\me\\Documents E:
    uv run python -m syncforge.interfaces.cli.lab versions Documents report.pdf
    uv run python -m syncforge.interfaces.cli.lab protect Documents report.pdf 1
    uv run python -m syncforge.interfaces.cli.lab unprotect Documents report.pdf 1
    uv run python -m syncforge.interfaces.cli.lab restore-files Documents [Docs\\report.pdf]
        [--version 2] [--to C:\\Restored]
    uv run python -m syncforge.interfaces.cli.lab cleanup E: [--as-of 2027-12-31] [--free-mb 100]
    uv run python -m syncforge.interfaces.cli.lab verify E:
    uv run python -m syncforge.interfaces.cli.lab schedule-backup Documents [--every 1d]
    uv run python -m syncforge.interfaces.cli.lab schedule-verify E: [--every 7d]
    uv run python -m syncforge.interfaces.cli.lab schedules
    uv run python -m syncforge.interfaces.cli.lab unschedule 2
    uv run python -m syncforge.interfaces.cli.lab run-due
    uv run python -m syncforge.interfaces.cli.lab sync C:\\Users\\me\\Work E:
    uv run python -m syncforge.interfaces.cli.lab conflicts "Work sync"
    uv run python -m syncforge.interfaces.cli.lab resolve "Work sync" notes.txt --keep both

``list``, ``adopt``, ``history`` and ``scan`` never write on a drive. ``enroll`` and ``restore``
write only in the ``.syncforge`` folder of one removable drive, after a typed
confirmation. ``backup`` copies a folder of the computer to
``SyncForge Backups\\<name>`` on a recognised removable drive (confirmation the
first time). ``mirror`` makes a drive follow a folder (``SyncForge Mirrors\\<name>``):
moves are reproduced by renames, deletions go to ``SyncForge Trash`` after a yes.
``restore-files`` brings files back to the computer after a preview and a typed
confirmation; a current file is replaced only after a verified protection copy.
``versions``, ``protect`` and ``unprotect`` only touch the catalog.
``cleanup`` deletes old versions allowed by the retention rules, after a typed
confirmation; ``--as-of`` judges the rules at another date, to try them.
``verify`` reads back every copy of a drive and marks damaged or missing ones
(never deletes). ``run-due`` runs the automatic tasks that are due, asks nothing,
appends to ``automatic-runs.log`` and never sends mirror deletions to the trash;
the Windows Task Scheduler calls it (see docs/milestones/08-automation.md).
``sync`` makes a folder and ``SyncForge Sync\\<name>`` on a drive follow each other
both ways; deletions are applied only after YES, conflicts wait for ``resolve``.
The lab keeps its own catalog (``lab-catalog.sqlite3``), separate
from the future real catalog.
"""

import argparse
import contextlib
import os
import sqlite3
import sys
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Protocol, TextIO

import syncforge
from syncforge.application.errors import EntryNotFoundError, SyncForgeError
from syncforge.application.ports.sync import KeptCopy, SyncPair
from syncforge.application.ports.volumes import DriveType, ProbedVolume, VolumeProbe
from syncforge.application.volumes.adoption import adopt_volume
from syncforge.application.volumes.enrollment import enroll_volume, read_manifest
from syncforge.application.volumes.recovery_files import (
    encode_recovery_manifest,
    write_recovery_files,
)
from syncforge.application.volumes.restoration import restore_identity
from syncforge.domain.backups import BackupSet
from syncforge.domain.enums import (
    ConflictChoice,
    CopyCheck,
    IdentificationVerdict,
    RestoreAction,
    RestoreItemStatus,
    ScheduleKind,
    SetPolicy,
    SyncAction,
)
from syncforge.domain.errors import InvalidEntityStateError
from syncforge.domain.identifiers import SyncPairId, VolumeId, new_volume_id
from syncforge.domain.paths import RelativePath, make_relative_path
from syncforge.domain.restores import RestoreRequest
from syncforge.domain.retention import (
    CleanupPlan,
    StoredVersion,
    judge,
    plan_cleanup,
    space_level,
)
from syncforge.domain.schedules import Schedule, format_period, parse_period
from syncforge.domain.sync import SyncPlan
from syncforge.domain.volumes import (
    Identification,
    ManifestCorrupted,
    ManifestReading,
    VolumeObservation,
)
from syncforge.engines.backup import BackupEngine
from syncforge.engines.cleanup import CleanupEngine
from syncforge.engines.integrity import IntegrityChecker
from syncforge.engines.mirror import MirrorPlan, plan_mirror
from syncforge.engines.restore import RestoreEngine, latest_requests, plan_restore
from syncforge.engines.scanner import Scanner
from syncforge.engines.two_way import TwoWaySync
from syncforge.engines.volume_identity import identify_volumes
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import catalog_id, open_catalog
from syncforge.infrastructure.catalog.integrity import SqliteIntegrityCatalog
from syncforge.infrastructure.catalog.recovery import SqliteRecoveryReader
from syncforge.infrastructure.catalog.restores import SqliteRestoreLog
from syncforge.infrastructure.catalog.retention import SqliteRetentionCatalog
from syncforge.infrastructure.catalog.scans import SqliteScanCatalog
from syncforge.infrastructure.catalog.schedules import SqliteScheduleCatalog
from syncforge.infrastructure.catalog.sync import SqliteSyncCatalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter
from syncforge.infrastructure.recovery import tool_source

OK, FAILED, REFUSED = 0, 1, 2
A = SyncAction


class Writer(Protocol):
    def write(self, text: str, /) -> int: ...


def lab_folder() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "SyncForge"


@dataclass(frozen=True, slots=True)
class Lab:
    probe: VolumeProbe
    catalog: sqlite3.Connection
    out: Writer
    confirm: Callable[[str], str]
    now: Callable[[], datetime]
    protection_root: Path | None = None
    """Where restore protection copies go (default: the lab folder)."""
    sync_store: Path | None = None
    """Where two-way synchronisation keeps old computer files (default: the lab folder)."""

    @property
    def registry(self) -> SqliteVolumeRegistry:
        return SqliteVolumeRegistry(self.catalog)

    def say(self, text: str) -> None:
        print(text, file=self.out)


def adapter_for(probed: ProbedVolume) -> LocalVolumeAdapter:
    # The adapter's own identifier is irrelevant here: only files are read or written.
    return LocalVolumeAdapter(
        Path(probed.mount_point), new_volume_id(), label=probed.label or probed.mount_point
    )


def observe(probed: ProbedVolume) -> VolumeObservation:
    manifest: ManifestReading
    try:
        manifest = read_manifest(adapter_for(probed))
    except SyncForgeError as error:
        manifest = ManifestCorrupted(f"Could not read the manifest: {error.message}")
    return VolumeObservation(probed.mount_point, probed.label, probed.hints, manifest)


def identify_all(lab: Lab) -> list[tuple[ProbedVolume, Identification]]:
    volumes = lab.probe.list_volumes()
    results = identify_volumes([observe(v) for v in volumes], lab.registry.known_volumes())
    return list(zip(volumes, results, strict=True))


def describe(result: Identification, probed: ProbedVolume) -> str:
    hints = probed.hints
    size = "?" if hints.capacity_bytes is None else f"{hints.capacity_bytes / 1e9:.1f} GB"
    lines = [
        f"{probed.mount_point}  {probed.label or '(no label)'}  [{probed.drive_type}]"
        f"  {hints.file_system or '?'}  {size}  serial {hints.volume_serial or '?'}",
        f"    verdict: {result.verdict}  confidence: {result.confidence}"
        f"  state: {result.state}  writes allowed: {'yes' if result.writes_allowed else 'no'}",
        f"    {result.reason}",
    ]
    if result.volume_id is not None:
        lines.append(f"    identity: {result.volume_id}")
    lines.extend(
        f"    could be: {candidate}"
        for candidate in result.candidates
        if candidate != result.volume_id
    )
    return "\n".join(lines)


def find(lab: Lab, target: str) -> tuple[ProbedVolume, Identification] | None:
    wanted = target.rstrip("\\/").upper()
    for probed, result in identify_all(lab):
        if probed.mount_point.rstrip("\\/").upper() == wanted:
            return probed, result
    lab.say(f"No ready volume at {target}.")
    return None


def command_list(lab: Lab) -> int:
    found = identify_all(lab)
    for probed, result in found:
        if result.writes_allowed and result.volume_id is not None:
            lab.registry.record_seen(
                result.volume_id,
                label=probed.label or "",
                mount_point=probed.mount_point,
                at=lab.now(),
            )
        lab.say(describe(result, probed))
    lab.say(f"{len(found)} volume(s).")
    return OK


def _writable_removable(lab: Lab, probed: ProbedVolume) -> bool:
    if probed.drive_type is not DriveType.REMOVABLE:
        lab.say("The lab only writes on removable drives (USB keys).")
        return False
    if probed.read_only:
        lab.say("This drive is read-only.")
        return False
    return True


def _confirmed(lab: Lab, message: str) -> bool:
    lab.say(message)
    if lab.confirm("Type YES to continue: ").strip() != "YES":
        lab.say("Cancelled. Nothing was changed.")
        return False
    return True


def command_enroll(lab: Lab, target: str) -> int:
    found = find(lab, target)
    if found is None:
        return REFUSED
    probed, _ = found
    if not _writable_removable(lab, probed):
        return REFUSED
    if not _confirmed(
        lab,
        f"SyncForge will create the folder .syncforge on {probed.mount_point} "
        f"({probed.label or 'no label'}). Your files are not touched.",
    ):
        return FAILED
    try:
        manifest = enroll_volume(
            adapter_for(probed),
            probed.hints,
            now=lab.now,
            application_version=syncforge.__version__,
            catalog_id=catalog_id(lab.catalog),
        )
        lab.registry.enrol(
            manifest.volume_id,
            label=probed.label or "",
            hints=probed.hints,
            mount_point=probed.mount_point,
            at=manifest.created_at,
        )
    except SyncForgeError as error:
        lab.say(f"Refused: {error.message}")
        return FAILED
    lab.say(f"Prepared. Identity: {manifest.volume_id}")
    return OK


def command_adopt(lab: Lab, target: str) -> int:
    found = find(lab, target)
    if found is None:
        return REFUSED
    probed, result = found
    if result.verdict is not IdentificationVerdict.UNKNOWN_MANIFEST:
        lab.say(f"Nothing to adopt: the verdict is {result.verdict}.")
        return REFUSED
    if not _confirmed(
        lab,
        f"{probed.mount_point} was prepared by SyncForge as {result.volume_id} but is not in "
        "this catalog.\nSyncForge will add it to the catalog. Nothing is written on the drive.",
    ):
        return FAILED
    try:
        volume_id = adopt_volume(adapter_for(probed), result, lab.registry, at=lab.now())
    except SyncForgeError as error:
        lab.say(f"Refused: {error.message}")
        return FAILED
    lab.say(f"Adopted: {volume_id}")
    return OK


def command_restore(lab: Lab, target: str) -> int:
    found = find(lab, target)
    if found is None:
        return REFUSED
    probed, result = found
    if result.verdict is not IdentificationVerdict.HINTS_MATCH:
        lab.say(f"Nothing to restore: the verdict is {result.verdict}.")
        lab.say("Restoring needs a drive without manifest matching exactly one known drive.")
        return REFUSED
    if not _writable_removable(lab, probed):
        return REFUSED
    (candidate,) = result.candidates
    record = lab.registry.get(candidate)
    if record is None:
        lab.say("The candidate is no longer in the catalog.")
        return REFUSED
    if not _confirmed(
        lab,
        f"{probed.mount_point} looks like the drive {candidate} "
        f"(prepared on {record.enrolled_at:%Y-%m-%d}, last label {record.label or '(none)'!r}).\n"
        "SyncForge will give it this identity back. Only answer YES if it is that drive.",
    ):
        return FAILED
    try:
        restore_identity(
            adapter_for(probed),
            result,
            lab.registry,
            confirmed_identity=candidate,
            now=lab.now,
            application_version=syncforge.__version__,
            catalog_id=catalog_id(lab.catalog),
        )
    except SyncForgeError as error:
        lab.say(f"Refused: {error.message}")
        return FAILED
    lab.say(f"Identity restored: {candidate}")
    return OK


def command_history(lab: Lab, target: str) -> int:
    found = find(lab, target)
    if found is None:
        return REFUSED
    _, result = found
    if result.volume_id is None or lab.registry.get(result.volume_id) is None:
        lab.say("This drive has no history in the lab catalog.")
        return REFUSED
    for event in lab.registry.events(result.volume_id):
        details = ", ".join(f"{key}={value}" for key, value in event.details)
        lab.say(f"{event.occurred_at:%Y-%m-%d %H:%M:%S} UTC  {event.kind}  {details}".rstrip())
    return OK


SCAN_DETAILS_LIMIT = 30


def command_scan(lab: Lab, target: str) -> int:
    found = find(lab, target)
    if found is None:
        return REFUSED
    probed, result = found
    if not result.writes_allowed or result.volume_id is None:
        lab.say(f"Scan refused: the drive is not recognised (verdict {result.verdict}).")
        return REFUSED
    catalog = SqliteScanCatalog(lab.catalog)
    try:
        report = Scanner(adapter_for(probed), catalog, clock=lab.now).scan(result.volume_id)
    except SyncForgeError as error:
        lab.say(f"Scan failed: {error.message}")
        return FAILED
    counts = ", ".join(f"{verdict}: {count}" for verdict, count in sorted(report.counts.items()))
    lab.say(f"Scan {report.status}. {counts or 'no file'}.")
    lab.say(f"Hashed {report.bytes_hashed} bytes; reused {report.hashes_reused} hash(es).")
    changes = [o for o in catalog.observations(report.scan_id) if o.verdict != "unchanged"]
    for observation in changes[:SCAN_DETAILS_LIMIT]:
        origin = f" (from {observation.moved_from})" if observation.moved_from else ""
        note = f" - {observation.note}" if observation.note else ""
        lab.say(f"  {observation.verdict:<10} {observation.path}{origin}{note}")
    if len(changes) > SCAN_DETAILS_LIMIT:
        lab.say(f"  ... and {len(changes) - SCAN_DETAILS_LIMIT} more.")
    return OK


def command_backup(lab: Lab, source_folder: str, target: str) -> int:
    return _run_set(lab, source_folder, target, SetPolicy.VERSIONED)


def command_mirror(lab: Lab, source_folder: str, target: str) -> int:
    return _run_set(lab, source_folder, target, SetPolicy.MIRROR)


def _say_plan(lab: Lab, plan: MirrorPlan) -> None:
    lab.say(
        f"Plan: {len(plan.new)} new, {len(plan.modified)} modified, {len(plan.moves)} moved or"
        f" renamed, {len(plan.deletions)} deleted from the computer, {plan.unchanged} unchanged."
    )
    lines = (
        [f"  new        {path}" for path in plan.new]
        + [f"  modified   {path}" for path in plan.modified]
        + [f"  move       {old} -> {new}" for old, new in plan.moves]
        + [f"  deleted    {path}" for path in plan.deletions]
        + [f"  unreadable {path} - {reason}" for path, reason in plan.unreadable]
    )
    for line in lines[:SCAN_DETAILS_LIMIT]:
        lab.say(line)
    if len(lines) > SCAN_DETAILS_LIMIT:
        lab.say(f"  ... and {len(lines) - SCAN_DETAILS_LIMIT} more.")


def _run_set(
    lab: Lab, source_folder: str, target: str, policy: SetPolicy, *, automatic: bool = False
) -> int:
    """``automatic``: no question is asked (run-due); an unknown set is refused and
    mirror deletions are only reported, never sent to the trash (D07-d)."""
    mirror = policy is SetPolicy.MIRROR
    what = "Mirror" if mirror else "Backup"
    source_path = Path(source_folder)
    if not source_path.is_dir():
        lab.say(f"The source folder does not exist: {source_folder}")
        return REFUSED
    found = find(lab, target)
    if found is None:
        return REFUSED
    probed, result = found
    if not _writable_removable(lab, probed):
        return REFUSED
    if not result.writes_allowed or result.volume_id is None:
        lab.say(f"{what} refused: the drive is not recognised (verdict {result.verdict}).")
        return REFUSED
    if source_path.resolve().is_relative_to(Path(probed.mount_point).resolve()):
        lab.say("The source folder is on the destination drive: choose another folder.")
        return REFUSED
    folder = source_path.resolve().name
    name = f"{folder} mirror" if mirror else folder
    top = "SyncForge Mirrors" if mirror else "SyncForge Backups"
    catalog = SqliteBackupCatalog(lab.catalog)
    backup_set = catalog.find_set(name)
    if backup_set is not None and backup_set.policy is not policy:
        lab.say(f"The name {name!r} is already used by a {backup_set.policy} set.")
        return REFUSED
    if backup_set is not None and backup_set.destination_volume_id != result.volume_id:
        lab.say(f"{name!r} belongs to another drive.")
        return REFUSED
    source_root = Path(backup_set.source_root) if backup_set else source_path.resolve()
    source = LocalVolumeAdapter(source_root, new_volume_id(), label=folder)
    plan: MirrorPlan | None = None
    if mirror:
        tracked = catalog.tracked_files(backup_set.id) if backup_set else {}
        plan = plan_mirror(source, tracked)
        _say_plan(lab, plan)
    if backup_set is None and automatic:
        lab.say(f"{name!r} does not exist any more: run it by hand once.")
        return REFUSED
    if backup_set is None:
        if mirror:
            text = (
                f"New mirror {name!r}: {source_root} -> {probed.mount_point}{top}\\{folder}\n"
                "The drive will follow this folder. Your source files are only read.\n"
                "Older versions and deleted files are kept on the drive, never erased."
            )
        else:
            text = (
                f"New backup {name!r}: {source_root} -> {probed.mount_point}{top}\\{folder}\n"
                "Your source files are only read. Older versions are kept on the drive."
            )
        if not _confirmed(lab, text):
            return FAILED
        backup_set = catalog.create_set(
            name,
            source_root=str(source_root),
            destination_volume_id=result.volume_id,
            destination_root=make_relative_path(f"{top}/{folder}"),
            at=lab.now(),
            policy=policy,
        )
    trash: list[RelativePath] = []
    if plan is not None and plan.deletions and automatic:
        lab.say(
            f"{len(plan.deletions)} file(s) were deleted from the computer: their copies stay"
            " in the mirror. Run the mirror by hand to send them to SyncForge Trash."
        )
    elif plan is not None and plan.deletions:
        lab.say(f"{len(plan.deletions)} file(s) were deleted from the computer.")
        if (
            lab.confirm(
                "Type YES to move their copies to SyncForge Trash on the drive"
                " (anything else keeps them): "
            ).strip()
            == "YES"
        ):
            trash = plan.deletions
        else:
            lab.say("Their copies stay in the mirror; you will be asked again next time.")
    engine = BackupEngine(catalog, clock=lab.now, file_system_name=probed.hints.file_system)
    report = engine.run(
        backup_set,
        source,
        adapter_for(probed),
        result,
        moves=plan.moves if plan is not None else (),
        trash=trash,
    )
    counts = ", ".join(
        f"{status}: {report.count(status)}"
        for status in sorted({item.status for item in report.items})
    )
    lab.say(f"{what} {report.status}. {counts or 'no file'}. {report.bytes_copied} bytes copied.")
    if report.leftovers_removed:
        lab.say(f"Removed {report.leftovers_removed} unfinished temporary file(s) of a past run.")
    if report.note:
        lab.say(report.note)
        if "Not enough free space" in report.note:
            lab.say(f"To make room with the retention rules, try: cleanup {probed.mount_point}")
    details = [item for item in report.items if item.status != "unchanged"]
    for item in details[:SCAN_DETAILS_LIMIT]:
        reason = f" - {item.reason}" if item.reason else ""
        lab.say(f"  {item.status:<10} {item.path}{reason}")
    if len(details) > SCAN_DETAILS_LIMIT:
        lab.say(f"  ... and {len(details) - SCAN_DETAILS_LIMIT} more.")
    _refresh_recovery(lab, probed, result.volume_id)
    return OK if report.status == "completed" else FAILED


def _refresh_recovery(lab: Lab, probed: ProbedVolume, volume_id: VolumeId) -> None:
    """Rewrite .syncforge/recovery on the drive (D08.5); a failure is reported, not fatal."""
    try:
        manifest = encode_recovery_manifest(
            volume_id=volume_id,
            generated_at=lab.now(),
            application_version=syncforge.__version__,
            sets=[
                *SqliteRecoveryReader(lab.catalog).sets_on(volume_id),
                *SqliteSyncCatalog(lab.catalog).recovery_sets(volume_id),
            ],
        )
        write_recovery_files(adapter_for(probed), manifest=manifest, tool_source=tool_source())
    except SyncForgeError as error:
        lab.say(f"Warning: the recovery files on the drive could not be updated: {error.message}")
        return
    lab.say("Recovery files updated on the drive (.syncforge\\recovery).")


def _size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024**2:
        return f"{size / 1024:.1f} KB"
    return f"{size / 1024**2:.1f} MB"


def _file_versions(
    lab: Lab, set_name: str, file: str
) -> tuple[SqliteRetentionCatalog, list[StoredVersion]] | None:
    catalog = SqliteBackupCatalog(lab.catalog)
    backup_set = catalog.find_set(set_name)
    if backup_set is None:
        names = ", ".join(s.name for s in catalog.list_sets()) or "none"
        lab.say(f"No backup named {set_name!r} (backups: {names}).")
        return None
    path: RelativePath = make_relative_path(file.replace("\\", "/"))
    tracked = catalog.tracked_files(backup_set.id).get(path)
    if tracked is None:
        lab.say(f"{file} is not in the backup {set_name!r}.")
        return None
    retention = SqliteRetentionCatalog(lab.catalog)
    versions = retention.versions_of_file(backup_set.destination_volume_id, tracked.file_id)
    return retention, versions


def command_versions(lab: Lab, set_name: str, file: str) -> int:
    found = _file_versions(lab, set_name, file)
    if found is None:
        return REFUSED
    _, versions = found
    verdicts = {j.copy.copy_id: j.verdict for j in judge(versions, now=lab.now())}
    for number, version in enumerate(versions, start=1):
        lab.say(
            f"{number}. {version.backed_up_at:%Y-%m-%d %H:%M:%S} UTC"
            f"  {_size(version.size_bytes):>9}  {verdicts[version.copy_id]:<9}  {version.path}"
        )
    return OK


def command_protect(lab: Lab, set_name: str, file: str, number: int, *, protect: bool) -> int:
    found = _file_versions(lab, set_name, file)
    if found is None:
        return REFUSED
    retention, versions = found
    if not 1 <= number <= len(versions):
        lab.say(f"Choose a number between 1 and {len(versions)} (see the versions command).")
        return REFUSED
    version = versions[number - 1]
    if protect:
        changed = retention.protect(version.version_id, at=lab.now(), note=None)
        lab.say(
            f"Version {number} protected."
            if changed
            else f"Version {number} was already protected."
        )
    else:
        changed = retention.unprotect(version.version_id)
        lab.say(
            f"Version {number} is no longer protected."
            if changed
            else f"Version {number} was not protected."
        )
    return OK


def command_cleanup(lab: Lab, target: str, as_of: str | None, free_mb: int | None) -> int:
    found = find(lab, target)
    if found is None:
        return REFUSED
    probed, result = found
    if not _writable_removable(lab, probed):
        return REFUSED
    if not result.writes_allowed or result.volume_id is None:
        lab.say(f"Clean-up refused: the drive is not recognised (verdict {result.verdict}).")
        return REFUSED
    adapter = adapter_for(probed)
    capacity = probed.hints.capacity_bytes
    if capacity:
        used = capacity - adapter.free_bytes
        lab.say(
            f"Drive {probed.mount_point}: {_size(adapter.free_bytes)} free of {_size(capacity)}"
            f" ({used * 100 // capacity} % used, level {space_level(used, capacity)})."
        )
    now = lab.now()
    if as_of is not None:
        now = datetime.combine(date.fromisoformat(as_of), time(12), tzinfo=UTC)
        lab.say(f"Rules judged as if today were {as_of} (lab simulation).")
    retention = SqliteRetentionCatalog(lab.catalog)
    sync_catalog = SqliteSyncCatalog(lab.catalog)
    target_bytes = None if free_mb is None else free_mb * 1024**2
    plan = plan_cleanup(
        [
            *retention.stored_versions(result.volume_id),
            *sync_catalog.retention_copies(result.volume_id),
        ],
        now=now,
        target_bytes=target_bytes,
    )
    kept_by_id = {
        kept.id: (pair, kept)
        for pair in sync_catalog.list_pairs()
        if pair.volume_id == result.volume_id
        for kept in sync_catalog.kept(pair.id)
    }
    if not plan.copies:
        lab.say("Nothing to delete: the rules keep every remaining version.")
        return OK if plan.enough else FAILED
    lab.say(f"Old versions the rules allow to delete ({len(plan.copies)}, oldest first):")
    for copy in plan.copies[:SCAN_DETAILS_LIMIT]:
        lab.say(
            f"  {copy.backed_up_at:%Y-%m-%d %H:%M} UTC  {_size(copy.size_bytes):>9}  {copy.path}"
        )
    if len(plan.copies) > SCAN_DETAILS_LIMIT:
        lab.say(f"  ... and {len(plan.copies) - SCAN_DETAILS_LIMIT} more.")
    if not plan.enough:
        lab.say(
            f"Warning: this frees {_size(plan.freed_bytes)}, less than the "
            f"{_size(target_bytes or 0)} asked. The rest is kept by the rules."
        )
    if not _confirmed(
        lab,
        f"Delete these {len(plan.copies)} old version(s) ({_size(plan.freed_bytes)})?\n"
        "Current versions and protected versions are never deleted.",
    ):
        return FAILED
    backup_copies = tuple(c for c in plan.copies if c.copy_id not in kept_by_id)
    engine = CleanupEngine(retention, clock=lab.now)
    report = engine.execute(
        CleanupPlan(backup_copies, plan.prunable_bytes, plan.target_bytes),
        result.volume_id,
        adapter,
        result,
        now=now,
    )
    sync_engine = TwoWaySync(sync_catalog, clock=lab.now)
    by_pair: dict[SyncPairId, tuple[SyncPair, list[KeptCopy]]] = {}
    for copy in plan.copies:
        if copy.copy_id in kept_by_id:
            pair, kept = kept_by_id[copy.copy_id]
            by_pair.setdefault(pair.id, (pair, []))[1].append(kept)
    for pair, copies in by_pair.values():
        deleted, skipped = sync_engine.delete_kept(pair, copies, adapter)
        report.deleted.extend(c for c in plan.copies if c.copy_id in {d.id for d in deleted})
        for kept, reason in skipped:
            report.skipped.append((next(c for c in plan.copies if c.copy_id == kept.id), reason))
    lab.say(f"Deleted {len(report.deleted)} old version(s), {_size(report.freed_bytes)} freed.")
    for copy, reason in report.skipped:
        lab.say(f"  kept     {copy.path} - {reason}")
    for copy, reason in report.unrecorded:
        lab.say(f"  deleted but not recorded  {copy.path} - {reason}")
    _refresh_recovery(lab, probed, result.volume_id)
    return OK if not report.skipped and not report.unrecorded else FAILED


def _drive_of(lab: Lab, volume_id: VolumeId) -> tuple[ProbedVolume, Identification] | None:
    for probed, result in identify_all(lab):
        if result.writes_allowed and result.volume_id == volume_id:
            return probed, result
    return None


def _deleted_requests(
    lab: Lab, backup_set: BackupSet, under: RelativePath | None
) -> list[RestoreRequest]:
    """Latest copy of every file no longer in the source (trash first, D02-b)."""
    requests: list[RestoreRequest] = []
    for entry in SqliteRecoveryReader(lab.catalog).read_set(backup_set).files:
        if entry.present or not entry.copies:
            continue
        if under is not None and entry.path != under and under not in entry.path.parents:
            continue
        copy = entry.copies[-1]
        requests.append(RestoreRequest(entry.path, copy.copy_path, copy.sha256, copy.size_bytes))
    return requests


def command_restore_files(
    lab: Lab,
    set_name: str,
    file: str | None,
    version: int | None,
    to: str | None,
    *,
    deleted: bool = False,
) -> int:
    catalog = SqliteBackupCatalog(lab.catalog)
    backup_set = catalog.find_set(set_name)
    if backup_set is None:
        names = ", ".join(s.name for s in catalog.list_sets()) or "none"
        lab.say(f"No backup named {set_name!r} (backups: {names}).")
        return REFUSED
    found = _drive_of(lab, backup_set.destination_volume_id)
    if found is None:
        record = lab.registry.get(backup_set.destination_volume_id)
        label = record.label if record is not None else "?"
        lab.say(
            f"Connect the drive of {set_name!r} (label {label!r}, identity"
            f" {backup_set.destination_volume_id}): its copies are needed."
        )
        return REFUSED
    probed, result = found
    target_root = Path(to) if to is not None else Path(backup_set.source_root)
    if not target_root.is_dir():
        if to is None:
            lab.say(
                f"The original folder {target_root} no longer exists. It is never recreated"
                " silently: create it yourself, or choose a folder with --to."
            )
        else:
            lab.say(f"The folder {target_root} does not exist: create it first.")
        return REFUSED
    if target_root.resolve().is_relative_to(Path(probed.mount_point).resolve()):
        lab.say("The destination is on the backup drive itself: choose a folder of the computer.")
        return REFUSED
    path = None if file is None else make_relative_path(file.replace("\\", "/"))
    tracked = catalog.tracked_files(backup_set.id)
    if deleted and version is not None:
        lab.say("Choose either --deleted or --version.")
        return REFUSED
    if deleted:
        requests = _deleted_requests(lab, backup_set, path)
    elif version is not None:
        if path is None or path not in tracked:
            lab.say("--version needs one file of the backup (see the versions command).")
            return REFUSED
        retention = SqliteRetentionCatalog(lab.catalog)
        versions = retention.versions_of_file(
            backup_set.destination_volume_id, tracked[path].file_id
        )
        if not 1 <= version <= len(versions):
            lab.say(f"Choose a version between 1 and {len(versions)}.")
            return REFUSED
        chosen = versions[version - 1]
        requests = [RestoreRequest(path, chosen.path, chosen.sha256, chosen.size_bytes)]
    else:
        requests = latest_requests(tracked, backup_set.destination_root, under=path)
    if not requests:
        lab.say(f"Nothing in {set_name!r} matches {file!r}.")
        return REFUSED
    target = LocalVolumeAdapter(target_root, new_volume_id(), label=target_root.name)
    drive = adapter_for(probed)
    plan = plan_restore(requests, drive, target, free_bytes=target.free_bytes)
    lab.say(
        f"Restore plan: {probed.mount_point} -> {target_root}\n"
        f"  {plan.count(RestoreAction.CREATE)} to create,"
        f" {plan.count(RestoreAction.REPLACE)} to replace (current file protected first),"
        f" {plan.count(RestoreAction.IDENTICAL)} already identical,"
        f" {plan.count(RestoreAction.BLOCKED)} blocked.\n"
        f"  {_size(plan.bytes_to_write)} to write; {_size(plan.space_needed)} needed"
        f" with protection copies and reserve; {_size(plan.free_bytes)} free."
    )
    shown = [item for item in plan.items if item.action is not RestoreAction.IDENTICAL]
    for item in shown[:SCAN_DETAILS_LIMIT]:
        reason = f" - {item.reason}" if item.reason else ""
        lab.say(f"  {item.action:<9} {item.request.target}{reason}")
    if len(shown) > SCAN_DETAILS_LIMIT:
        lab.say(f"  ... and {len(shown) - SCAN_DETAILS_LIMIT} more.")
    if not plan.enough_space:
        lab.say("Not enough free space at the destination: nothing was restored.")
        return REFUSED
    to_write = plan.count(RestoreAction.CREATE) + plan.count(RestoreAction.REPLACE)
    if to_write == 0:
        lab.say("Nothing to restore.")
        return OK if plan.count(RestoreAction.BLOCKED) == 0 else FAILED
    if not _confirmed(lab, f"Restore {to_write} file(s) to {target_root}?"):
        return FAILED
    protection = None
    protection_folder = None
    if plan.count(RestoreAction.REPLACE):
        base = lab.protection_root or lab_folder() / "Restore protection"
        stamp = lab.now().astimezone(UTC).strftime("%Y%m%d-%H%M%S")
        protection_folder = base / stamp / backup_set.name
        protection_folder.mkdir(parents=True, exist_ok=False)
        protection = LocalVolumeAdapter(protection_folder, new_volume_id(), label="protection")
    engine = RestoreEngine(SqliteRestoreLog(lab.catalog), clock=lab.now)
    report = engine.run(
        plan,
        drive=drive,
        drive_volume_id=backup_set.destination_volume_id,
        identification=result,
        target=target,
        protection=protection,
        set_id=backup_set.id,
    )
    counts = ", ".join(
        f"{status}: {report.count(status)}"
        for status in sorted({item.status for item in report.items})
    )
    lab.say(f"Restore {report.status}. {counts}. {_size(report.bytes_written)} written.")
    if report.note:
        lab.say(report.note)
    for item in [i for i in report.items if i.status is not RestoreItemStatus.IDENTICAL][
        :SCAN_DETAILS_LIMIT
    ]:
        reason = f" - {item.reason}" if item.reason else ""
        lab.say(f"  {item.status:<9} {item.target}{reason}")
    if protection_folder is not None and any(i.protection for i in report.items):
        lab.say(f"Previous versions of replaced files are kept in: {protection_folder}")
    return OK if report.status == "completed" else FAILED


def _verify(lab: Lab, probed: ProbedVolume, result: Identification) -> int:
    volume_id = result.volume_id
    if not result.writes_allowed or volume_id is None:
        lab.say(f"Check refused: the drive is not recognised (verdict {result.verdict}).")
        return REFUSED
    integrity = SqliteIntegrityCatalog(lab.catalog)
    report = IntegrityChecker(integrity, clock=lab.now).check(
        volume_id, adapter_for(probed), result
    )
    lab.say(
        f"Drive {probed.mount_point} checked: {report.count(CopyCheck.VERIFIED)} copies verified,"
        f" {report.count(CopyCheck.DAMAGED)} damaged, {report.count(CopyCheck.MISSING)} missing"
        f" ({_size(report.bytes_read)} read)."
    )
    sync_healthy = _verify_pairs(lab, probed, volume_id)
    problems = [(c, check) for c, check in report.results if check is not CopyCheck.VERIFIED]
    for copy, check in problems[:SCAN_DETAILS_LIMIT]:
        lab.say(f"  {check:<8} {copy.path}")
    if len(problems) > SCAN_DETAILS_LIMIT:
        lab.say(f"  ... and {len(problems) - SCAN_DETAILS_LIMIT} more.")
    if problems:
        lab.say(
            "These copies are no longer trusted. Nothing was deleted; the next backup copies"
            " the files again if they are still on the computer."
        )
    _refresh_recovery(lab, probed, volume_id)
    return OK if report.healthy and sync_healthy else FAILED


def _verify_pairs(lab: Lab, probed: ProbedVolume, volume_id: VolumeId) -> bool:
    """Drive files of the two-way synchronisations on this drive (milestone 06 c)."""
    catalog = SqliteSyncCatalog(lab.catalog)
    healthy = True
    for pair in catalog.list_pairs():
        if pair.volume_id != volume_id:
            continue
        check = TwoWaySync(catalog, clock=lab.now).check_drive(pair, adapter_for(probed))
        lab.say(
            f"Synchronisation {pair.name!r}: {check.verified} files verified,"
            f" {len(check.damaged)} damaged, {len(check.missing)} missing,"
            f" {len(check.edited)} edited on the drive since the last synchronisation."
        )
        for path in check.damaged[:SCAN_DETAILS_LIMIT]:
            lab.say(f"  damaged  {path}")
        for path in check.missing[:SCAN_DETAILS_LIMIT]:
            lab.say(f"  missing  {path}")
        if check.damaged:
            lab.say(
                "  The next synchronisation replaces damaged files from the computer"
                " (the damaged copy is set aside, never deleted)."
            )
        healthy = healthy and not check.damaged and not check.missing
    return healthy


def command_verify(lab: Lab, target: str) -> int:
    found = find(lab, target)
    if found is None:
        return REFUSED
    return _verify(lab, *found)


def _task_name(lab: Lab, schedule: Schedule) -> str:
    if schedule.pair_id is not None:
        for pair in SqliteSyncCatalog(lab.catalog).list_pairs():
            if pair.id == schedule.pair_id:
                return f"synchronisation {pair.name!r}"
        return "a deleted synchronisation"
    if schedule.set_id is not None:
        for backup_set in SqliteBackupCatalog(lab.catalog).list_sets():
            if backup_set.id == schedule.set_id:
                kind = "mirror" if backup_set.policy is SetPolicy.MIRROR else "backup"
                return f"{kind} {backup_set.name!r}"
        return "a deleted backup"
    volume = lab.registry.get(schedule.volume_id)
    return f"check of drive {volume.label if volume else schedule.volume_id}"


def command_schedule_backup(lab: Lab, set_name: str, every: str) -> int:
    backup_set = SqliteBackupCatalog(lab.catalog).find_set(set_name)
    pair = SqliteSyncCatalog(lab.catalog).find_pair(set_name)
    if backup_set is None and pair is not None:
        return _schedule_sync(lab, pair, every)
    if backup_set is None:
        lab.say(f"No backup or mirror named {set_name!r}.")
        return REFUSED
    schedules = SqliteScheduleCatalog(lab.catalog)
    if any(s.set_id == backup_set.id for s in schedules.all()):
        lab.say(f"{set_name!r} is already automatic (see: schedules).")
        return REFUSED
    try:
        period = parse_period(every)
    except InvalidEntityStateError as error:
        lab.say(str(error))
        return REFUSED
    task = schedules.add(
        ScheduleKind.BACKUP,
        volume_id=backup_set.destination_volume_id,
        set_id=backup_set.id,
        period=period,
        at=lab.now(),
    )
    lab.say(f"Task {task.id}: {_task_name(lab, task)} every {format_period(period)}.")
    return OK


def _schedule_sync(lab: Lab, pair: SyncPair, every: str) -> int:
    schedules = SqliteScheduleCatalog(lab.catalog)
    if any(s.pair_id == pair.id for s in schedules.all()):
        lab.say(f"{pair.name!r} is already automatic (see: schedules).")
        return REFUSED
    try:
        period = parse_period(every)
    except InvalidEntityStateError as error:
        lab.say(str(error))
        return REFUSED
    task = schedules.add(
        ScheduleKind.SYNC, volume_id=pair.volume_id, pair_id=pair.id, period=period, at=lab.now()
    )
    lab.say(f"Task {task.id}: {_task_name(lab, task)} every {format_period(period)}.")
    return OK


def command_schedule_verify(lab: Lab, target: str, every: str) -> int:
    found = find(lab, target)
    if found is None:
        return REFUSED
    _, result = found
    if not result.writes_allowed or result.volume_id is None:
        lab.say(f"Refused: the drive is not recognised (verdict {result.verdict}).")
        return REFUSED
    schedules = SqliteScheduleCatalog(lab.catalog)
    if any(
        s.kind is ScheduleKind.VERIFY and s.volume_id == result.volume_id for s in schedules.all()
    ):
        lab.say("This drive is already checked automatically (see: schedules).")
        return REFUSED
    try:
        period = parse_period(every)
    except InvalidEntityStateError as error:
        lab.say(str(error))
        return REFUSED
    task = schedules.add(
        ScheduleKind.VERIFY, volume_id=result.volume_id, period=period, at=lab.now()
    )
    lab.say(f"Task {task.id}: {_task_name(lab, task)} every {format_period(period)}.")
    return OK


def command_schedules(lab: Lab) -> int:
    tasks = SqliteScheduleCatalog(lab.catalog).all()
    now = lab.now()
    for task in tasks:
        last = (
            "never run"
            if task.last_run_at is None
            else f"last done {task.last_run_at:%Y-%m-%d %H:%M} UTC"
        )
        status = f", last result {task.last_status}" if task.last_status else ""
        due = (
            "due now"
            if task.is_due(now)
            else (
                f"next {task.last_run_at + task.period:%Y-%m-%d %H:%M} UTC"
                if task.last_run_at
                else ""
            )
        )
        lab.say(
            f"  {task.id}. {_task_name(lab, task)} every {format_period(task.period)}:"
            f" {last}{status}; {due}"
        )
    lab.say(f"{len(tasks)} automatic task(s).")
    return OK


def command_unschedule(lab: Lab, number: int) -> int:
    schedules = SqliteScheduleCatalog(lab.catalog)
    try:
        name = _task_name(lab, schedules.get(number))
        schedules.remove(number)
    except EntryNotFoundError as error:
        lab.say(error.message)
        return REFUSED
    lab.say(f"Task {number} ({name}) removed. Nothing on the drives was touched.")
    return OK


def command_run_due(lab: Lab) -> int:
    """Run every automatic task that is due, without asking anything (D07.3, D07.4)."""
    now = lab.now()
    lab.say(f"== Automatic run {now:%Y-%m-%d %H:%M} UTC ==")
    schedules = SqliteScheduleCatalog(lab.catalog)
    due = [task for task in schedules.all() if task.is_due(now)]
    if not due:
        lab.say("Nothing is due.")
        return OK
    code = OK
    for task in due:
        name = _task_name(lab, task)
        found = _drive_of(lab, task.volume_id)
        if found is None:
            lab.say(f"{name}: due, but its drive is not connected. It runs when the drive is.")
            continue
        missed = task.missed(now)
        if missed:
            lab.say(f"{name}: {missed} run(s) missed (computer off or drive away); run once now.")
        lab.say(f"-- {name}")
        probed, result = found
        try:
            if task.kind is ScheduleKind.VERIFY:
                outcome = _verify(lab, probed, result)
            elif task.kind is ScheduleKind.SYNC:
                pair = next(
                    p for p in SqliteSyncCatalog(lab.catalog).list_pairs() if p.id == task.pair_id
                )
                outcome = command_sync(lab, pair.pc_root, probed.mount_point, automatic=True)
            else:
                backup_set = next(
                    s for s in SqliteBackupCatalog(lab.catalog).list_sets() if s.id == task.set_id
                )
                outcome = _run_set(
                    lab,
                    backup_set.source_root,
                    probed.mount_point,
                    backup_set.policy,
                    automatic=True,
                )
        except (SyncForgeError, StopIteration) as error:
            lab.say(f"{name}: failed - {getattr(error, 'message', error)}")
            outcome = FAILED
        # A check that finds damage did its work; a backup that failed is tried again.
        done = outcome == OK or (task.kind is ScheduleKind.VERIFY and outcome == FAILED)
        schedules.record_run(
            task.id,
            at=now,
            status="completed" if outcome == OK else "problems",
            done=done,
        )
        code = code if outcome == OK else FAILED
    return code


def _sync_store(lab: Lab) -> LocalVolumeAdapter:
    folder = lab.sync_store or lab_folder()
    folder.mkdir(parents=True, exist_ok=True)
    return LocalVolumeAdapter(folder, new_volume_id(), label="SyncForge")


def _pair_named(lab: Lab, name: str) -> SyncPair | None:
    pair = SqliteSyncCatalog(lab.catalog).find_pair(name)
    if pair is None:
        lab.say(f"No synchronisation named {name!r}.")
    return pair


def _say_sync_plan(lab: Lab, plan: SyncPlan) -> None:
    lab.say(
        f"Plan: {len(plan.of(A.TO_KEY))} to the drive, {len(plan.of(A.TO_PC))} to the computer,"
        f" {len(plan.of(A.DELETE_ON_KEY))} deleted on the computer,"
        f" {len(plan.of(A.DELETE_ON_PC))} deleted on the drive,"
        f" {len(plan.of(A.CONFLICT))} conflict(s),"
        f" {len(plan.of(A.MOVE_ON_KEY, A.MOVE_ON_PC))} moved or renamed,"
        f" {len(plan.of(A.REPAIR_KEY))} damaged drive copy(ies) to repair."
    )
    for path, reason in plan.unreadable[:SCAN_DETAILS_LIMIT]:
        lab.say(f"  unreadable {path} - {reason} (left as it is)")


def command_sync(lab: Lab, folder: str, target: str, *, automatic: bool = False) -> int:
    """Two-way synchronisation (D02.6, D02-c, D02-d, D02-e)."""
    pc_path = Path(folder)
    if not pc_path.is_dir():
        lab.say(f"The folder does not exist: {folder}")
        return REFUSED
    found = find(lab, target)
    if found is None:
        return REFUSED
    probed, result = found
    if not _writable_removable(lab, probed):
        return REFUSED
    if not result.writes_allowed or result.volume_id is None:
        lab.say(f"Synchronisation refused: the drive is not recognised ({result.verdict}).")
        return REFUSED
    if pc_path.resolve().is_relative_to(Path(probed.mount_point).resolve()):
        lab.say("The folder is on the drive itself: choose a folder of the computer.")
        return REFUSED
    name = f"{pc_path.resolve().name} sync"
    catalog = SqliteSyncCatalog(lab.catalog)
    pair = catalog.find_pair(name)
    if pair is not None and pair.volume_id != result.volume_id:
        lab.say(f"{name!r} belongs to another drive.")
        return REFUSED
    if pair is None:
        if automatic:
            lab.say(f"{name!r} does not exist any more: run it by hand once.")
            return REFUSED
        if SqliteBackupCatalog(lab.catalog).find_set(name) is not None:
            lab.say(f"The name {name!r} is already used by a backup.")
            return REFUSED
        key_root = make_relative_path(f"SyncForge Sync/{pc_path.resolve().name}")
        if not _confirmed(
            lab,
            f"New two-way synchronisation {name!r}: {pc_path.resolve()} <->"
            f" {probed.mount_point}{str(key_root).replace('/', chr(92))}\n"
            "Changes made on either side go to the other. An old file is always kept:"
            " on the drive in SyncForge Versions, on the computer in the SyncForge folder\n"
            "(Sync versions). Deletions are only proposed; conflicts wait for you.",
        ):
            return FAILED
        pair = catalog.create_pair(
            name,
            pc_root=str(pc_path.resolve()),
            volume_id=result.volume_id,
            key_root=key_root,
            at=lab.now(),
        )
    pc = LocalVolumeAdapter(Path(pair.pc_root), new_volume_id(), label=name)
    key = adapter_for(probed)
    engine = TwoWaySync(catalog, clock=lab.now)
    plan = engine.plan(pair, pc, key)
    _say_sync_plan(lab, plan)
    deletions = plan.of(A.DELETE_ON_KEY, A.DELETE_ON_PC)
    apply_deletions = False
    if deletions and automatic:
        lab.say(
            f"{len(deletions)} deletion(s) to confirm: run the synchronisation by hand to apply"
            " them. Nothing is deleted meanwhile."
        )
    elif deletions:
        for item in deletions[:SCAN_DETAILS_LIMIT]:
            side = "computer" if item.action is A.DELETE_ON_KEY else "drive"
            lab.say(f"  deleted on the {side}: {item.path}")
        apply_deletions = (
            lab.confirm(
                "Type YES to apply these deletions on the other side (the files go to a"
                " SyncForge trash, never erased; anything else keeps them): "
            ).strip()
            == "YES"
        )
        if not apply_deletions:
            lab.say("The files stay on both sides; you will be asked again next time.")
    report = engine.run(
        pair,
        plan,
        pc=pc,
        key=key,
        pc_store=_sync_store(lab),
        identification=result,
        apply_deletions=apply_deletions,
    )
    status = "completed" if not report.failed else "partial"
    lab.say(
        f"Synchronisation {status}. {report.count(A.TO_KEY)} to the drive,"
        f" {report.count(A.TO_PC)} to the computer,"
        f" {report.count(A.DELETE_ON_KEY) + report.count(A.DELETE_ON_PC)} deleted to a trash,"
        f" {report.count(A.CONFLICT, done=False)} conflict(s) waiting."
        f" {report.bytes_copied} bytes copied."
    )
    shown = [i for i in report.items if i.action not in (A.CONVERGED, A.FORGET)]
    for item in shown[:SCAN_DETAILS_LIMIT]:
        state = "done" if item.done else "waiting" if item.action in _SYNC_WAITING else "FAILED"
        note = f" - {item.note}" if item.note else ""
        lab.say(f"  {item.action:<13} {state:<7} {item.path}{note}")
    if len(shown) > SCAN_DETAILS_LIMIT:
        lab.say(f"  ... and {len(shown) - SCAN_DETAILS_LIMIT} more.")
    if report.count(A.CONFLICT, done=False):
        lab.say(f'To decide: conflicts "{name}", then resolve "{name}" <file> --keep pc|key|both')
    _refresh_recovery(lab, probed, result.volume_id)
    return OK if not report.failed else FAILED


_SYNC_WAITING = (A.CONFLICT, A.DELETE_ON_KEY, A.DELETE_ON_PC)


def command_conflicts(lab: Lab, name: str) -> int:
    pair = _pair_named(lab, name)
    if pair is None:
        return REFUSED
    conflicts = SqliteSyncCatalog(lab.catalog).open_conflicts(pair.id)
    found = _drive_of(lab, pair.volume_id)
    for path in conflicts:
        pc_file = Path(pair.pc_root, *path.parts)
        line = f"  {path}"
        if pc_file.is_file():
            stat = pc_file.stat()
            moment = datetime.fromtimestamp(stat.st_mtime, UTC)
            line += f"\n      computer: {_size(stat.st_size)}, modified {moment:%Y-%m-%d %H:%M} UTC"
        if found is not None:
            key_file = Path(found[0].mount_point, *pair.key_root.parts, *path.parts)
            if key_file.is_file():
                stat = key_file.stat()
                moment = datetime.fromtimestamp(stat.st_mtime, UTC)
                line += (
                    f"\n      drive:    {_size(stat.st_size)}, modified {moment:%Y-%m-%d %H:%M} UTC"
                )
        lab.say(line)
    lab.say(
        f"{len(conflicts)} conflict(s). Dates are shown to help you; SyncForge never uses them."
    )
    return OK


def command_resolve(lab: Lab, name: str, file: str, keep: str) -> int:
    pair = _pair_named(lab, name)
    if pair is None:
        return REFUSED
    found = _drive_of(lab, pair.volume_id)
    if found is None:
        lab.say("The drive of this synchronisation is not connected (or not recognised).")
        return REFUSED
    probed, result = found
    path = make_relative_path(file.replace("\\", "/"))
    choice = ConflictChoice(keep)
    what = {
        ConflictChoice.PC: "keep the computer's version on both sides (the drive's is kept in"
        " SyncForge Versions)",
        ConflictChoice.KEY: "keep the drive's version on both sides (the computer's is kept in"
        " Sync versions)",
        ConflictChoice.BOTH: "keep both: the drive's version gets a new name on both sides",
    }[choice]
    if not _confirmed(lab, f"Conflict on {path}: {what}."):
        return FAILED
    engine = TwoWaySync(SqliteSyncCatalog(lab.catalog), clock=lab.now)
    try:
        renamed = engine.resolve(
            pair,
            path,
            choice,
            pc=LocalVolumeAdapter(Path(pair.pc_root), new_volume_id(), label=name),
            key=adapter_for(probed),
            pc_store=_sync_store(lab),
            identification=result,
        )
    except SyncForgeError as error:
        lab.say(f"Not done: {error.message}")
        return REFUSED
    lab.say(f"Conflict on {path} resolved.")
    if renamed is not None:
        lab.say(f"The drive's version is now {renamed} on both sides.")
    if result.volume_id is not None:
        _refresh_recovery(lab, probed, result.volume_id)
    return OK


def default_probe() -> VolumeProbe:
    if sys.platform != "win32":
        raise SystemExit("The volume lab runs on Windows only.")
    from syncforge.infrastructure.platform.windows.probe import WindowsVolumeProbe

    return WindowsVolumeProbe()


def run(lab: Lab, argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="syncforge-lab", description="SyncForge volume lab.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="identify every connected volume (never writes on drives)")
    for name, text in (
        ("enroll", "prepare a removable drive"),
        ("adopt", "add a drive prepared elsewhere to this catalog"),
        ("restore", "give a drive whose manifest was deleted its identity back"),
        ("history", "show the history of a drive"),
        ("scan", "scan a recognised drive and show what changed"),
    ):
        commands.add_parser(name, help=text).add_argument("drive", help="for example E:")
    backup = commands.add_parser("backup", help="back up a folder to a recognised drive")
    backup.add_argument("source", help="folder of this computer")
    backup.add_argument("drive", help="for example E:")
    mirror = commands.add_parser("mirror", help="mirror a folder to a recognised drive")
    mirror.add_argument("source", help="folder of this computer")
    mirror.add_argument("drive", help="for example E:")
    versions = commands.add_parser("versions", help="list the versions of a backed-up file")
    versions.add_argument("backup", help="backup name, for example Documents")
    versions.add_argument("file", help="file inside the backup, for example Docs\\report.pdf")
    for name, text in (("protect", "protect a version"), ("unprotect", "remove a protection")):
        command = commands.add_parser(name, help=text)
        command.add_argument("backup")
        command.add_argument("file")
        command.add_argument("number", type=int, help="number shown by the versions command")
    restore_files = commands.add_parser(
        "restore-files", help="bring files back from a backup or a mirror, verified"
    )
    restore_files.add_argument("backup", help="backup name, for example Documents")
    restore_files.add_argument("file", nargs="?", help="one file or folder (default: everything)")
    restore_files.add_argument("--version", type=int, help="older version number (one file)")
    restore_files.add_argument("--to", help="restore into this folder instead of the original")
    restore_files.add_argument(
        "--deleted", action="store_true", help="files deleted from the source (mirror trash)"
    )
    commands.add_parser("verify", help="read back every copy of a drive").add_argument("drive")
    schedule_backup = commands.add_parser(
        "schedule-backup", help="run a backup or mirror automatically"
    )
    schedule_backup.add_argument("backup", help="backup or mirror name")
    schedule_backup.add_argument("--every", default="1d", help="period: 6h, 1d... (default 1d)")
    schedule_verify = commands.add_parser("schedule-verify", help="check a drive automatically")
    schedule_verify.add_argument("drive")
    schedule_verify.add_argument("--every", default="7d", help="period (default 7d)")
    commands.add_parser("schedules", help="list the automatic tasks")
    commands.add_parser("unschedule", help="remove an automatic task").add_argument(
        "number", type=int
    )
    commands.add_parser("run-due", help="run the tasks that are due, asking nothing")
    sync = commands.add_parser("sync", help="synchronise a folder and a drive both ways")
    sync.add_argument("source", help="folder of this computer")
    sync.add_argument("drive", help="for example E:")
    commands.add_parser("conflicts", help="list the conflicts of a synchronisation").add_argument(
        "sync", help="name, for example 'Work sync'"
    )
    resolve = commands.add_parser("resolve", help="decide a conflict")
    resolve.add_argument("sync", help="name, for example 'Work sync'")
    resolve.add_argument("file", help="file inside the synchronised folder")
    resolve.add_argument("--keep", required=True, choices=["pc", "key", "both"])
    cleanup = commands.add_parser("cleanup", help="delete old versions allowed by the rules")
    cleanup.add_argument("drive", help="for example E:")
    cleanup.add_argument("--as-of", help="judge the rules at this date (YYYY-MM-DD), to try them")
    cleanup.add_argument("--free-mb", type=int, help="stop once this much space is freed")
    args = parser.parse_args(argv)
    match args.command:
        case "list":
            return command_list(lab)
        case "enroll":
            return command_enroll(lab, args.drive)
        case "adopt":
            return command_adopt(lab, args.drive)
        case "restore":
            return command_restore(lab, args.drive)
        case "history":
            return command_history(lab, args.drive)
        case "scan":
            return command_scan(lab, args.drive)
        case "backup":
            return command_backup(lab, args.source, args.drive)
        case "mirror":
            return command_mirror(lab, args.source, args.drive)
        case "versions":
            return command_versions(lab, args.backup, args.file)
        case "protect" | "unprotect":
            return command_protect(
                lab, args.backup, args.file, args.number, protect=args.command == "protect"
            )
        case "restore-files":
            return command_restore_files(
                lab, args.backup, args.file, args.version, args.to, deleted=args.deleted
            )
        case "verify":
            return command_verify(lab, args.drive)
        case "schedule-backup":
            return command_schedule_backup(lab, args.backup, args.every)
        case "schedule-verify":
            return command_schedule_verify(lab, args.drive, args.every)
        case "schedules":
            return command_schedules(lab)
        case "unschedule":
            return command_unschedule(lab, args.number)
        case "run-due":
            return command_run_due(lab)
        case "sync":
            return command_sync(lab, args.source, args.drive)
        case "conflicts":
            return command_conflicts(lab, args.sync)
        case "resolve":
            return command_resolve(lab, args.sync, args.file, args.keep)
        case _:
            return command_cleanup(lab, args.drive, args.as_of, args.free_mb)


AUTOMATIC_LOG = "automatic-runs.log"
RUN_LOCK = "run-due.lock"
STALE_LOCK = timedelta(hours=12)


class _Tee:
    """Console (absent under pythonw) and log file together."""

    def __init__(self, *streams: TextIO | None) -> None:
        self._streams = [s for s in streams if s is not None]

    def write(self, text: str) -> int:
        for stream in self._streams:
            stream.write(text)
        return len(text)

    def flush(self) -> None:
        for stream in self._streams:
            stream.flush()


def take_run_lock(folder: Path, now: datetime) -> Path | None:
    """One automatic run at a time; a lock older than 12 hours is from a crash."""
    lock = folder / RUN_LOCK
    with contextlib.suppress(FileNotFoundError):
        age = now - datetime.fromtimestamp(lock.stat().st_mtime, UTC)
        if age > STALE_LOCK:
            lock.unlink()
    try:
        with lock.open("x", encoding="utf-8") as stream:
            stream.write(f"{os.getpid()}\n")
    except FileExistsError:
        return None
    return lock


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    folder = lab_folder()
    folder.mkdir(parents=True, exist_ok=True)
    automatic = arguments[:1] == ["run-due"]
    lock = None
    if automatic:
        lock = take_run_lock(folder, datetime.now(UTC))
        if lock is None:
            return OK  # another automatic run is working
    catalog = open_catalog(
        folder / "lab-catalog.sqlite3", application_version=syncforge.__version__
    )
    try:
        if automatic:
            with (folder / AUTOMATIC_LOG).open("a", encoding="utf-8") as log:
                lab = Lab(
                    default_probe(),
                    catalog,
                    _Tee(sys.stdout, log),
                    lambda _: "",  # an automatic run never says YES
                    lambda: datetime.now(UTC),
                )
                try:
                    return run(lab, arguments)
                except Exception:  # no console under the Task Scheduler: keep the reason
                    log.write(traceback.format_exc())
                    return FAILED
        lab = Lab(default_probe(), catalog, sys.stdout, input, lambda: datetime.now(UTC))
        return run(lab, arguments)
    finally:
        catalog.close()
        if lock is not None:
            lock.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
