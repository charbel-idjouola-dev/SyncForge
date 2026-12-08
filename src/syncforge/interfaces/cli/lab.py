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
    uv run python -m syncforge.interfaces.cli.lab cleanup E: [--as-of 2027-12-31] [--free-mb 100]

``list``, ``adopt``, ``history`` and ``scan`` never write on a drive. ``enroll`` and ``restore``
write only in the ``.syncforge`` folder of one removable drive, after a typed
confirmation. ``backup`` copies a folder of the computer to
``SyncForge Backups\\<name>`` on a recognised removable drive (confirmation the
first time). ``mirror`` makes a drive follow a folder (``SyncForge Mirrors\\<name>``):
moves are reproduced by renames, deletions go to ``SyncForge Trash`` after a yes.
``versions``, ``protect`` and ``unprotect`` only touch the catalog.
``cleanup`` deletes old versions allowed by the retention rules, after a typed
confirmation; ``--as-of`` judges the rules at another date, to try them.
The lab keeps its own catalog (``lab-catalog.sqlite3``), separate
from the future real catalog.
"""

import argparse
import os
import sqlite3
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import TextIO

import syncforge
from syncforge.application.errors import SyncForgeError
from syncforge.application.ports.volumes import DriveType, ProbedVolume, VolumeProbe
from syncforge.application.volumes.adoption import adopt_volume
from syncforge.application.volumes.enrollment import enroll_volume, read_manifest
from syncforge.application.volumes.restoration import restore_identity
from syncforge.domain.enums import IdentificationVerdict, SetPolicy
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.paths import RelativePath, make_relative_path
from syncforge.domain.retention import StoredVersion, judge, plan_cleanup, space_level
from syncforge.domain.volumes import (
    Identification,
    ManifestCorrupted,
    ManifestReading,
    VolumeObservation,
)
from syncforge.engines.backup import BackupEngine
from syncforge.engines.cleanup import CleanupEngine
from syncforge.engines.mirror import MirrorPlan, plan_mirror
from syncforge.engines.scanner import Scanner
from syncforge.engines.volume_identity import identify_volumes
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import catalog_id, open_catalog
from syncforge.infrastructure.catalog.retention import SqliteRetentionCatalog
from syncforge.infrastructure.catalog.scans import SqliteScanCatalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter

OK, FAILED, REFUSED = 0, 1, 2


def lab_folder() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "SyncForge"


@dataclass(frozen=True, slots=True)
class Lab:
    probe: VolumeProbe
    catalog: sqlite3.Connection
    out: TextIO
    confirm: Callable[[str], str]
    now: Callable[[], datetime]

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


def _run_set(lab: Lab, source_folder: str, target: str, policy: SetPolicy) -> int:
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
    if plan is not None and plan.deletions:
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
    return OK if report.status == "completed" else FAILED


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
    target_bytes = None if free_mb is None else free_mb * 1024**2
    plan = plan_cleanup(
        retention.stored_versions(result.volume_id), now=now, target_bytes=target_bytes
    )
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
    engine = CleanupEngine(retention, clock=lab.now)
    report = engine.execute(plan, result.volume_id, adapter, result, now=now)
    lab.say(f"Deleted {len(report.deleted)} old version(s), {_size(report.freed_bytes)} freed.")
    for copy, reason in report.skipped:
        lab.say(f"  kept     {copy.path} - {reason}")
    for copy, reason in report.unrecorded:
        lab.say(f"  deleted but not recorded  {copy.path} - {reason}")
    return OK if not report.skipped and not report.unrecorded else FAILED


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
        case _:
            return command_cleanup(lab, args.drive, args.as_of, args.free_mb)


def main(argv: Sequence[str] | None = None) -> int:
    folder = lab_folder()
    catalog = open_catalog(
        folder / "lab-catalog.sqlite3", application_version=syncforge.__version__
    )
    try:
        lab = Lab(default_probe(), catalog, sys.stdout, input, lambda: datetime.now(UTC))
        return run(lab, sys.argv[1:] if argv is None else argv)
    finally:
        catalog.close()


if __name__ == "__main__":
    raise SystemExit(main())
