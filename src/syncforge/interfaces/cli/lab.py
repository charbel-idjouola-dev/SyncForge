"""Volume lab: try identification and the catalog on real drives (Windows).

Usage::

    uv run python -m syncforge.interfaces.cli.lab list
    uv run python -m syncforge.interfaces.cli.lab enroll E:
    uv run python -m syncforge.interfaces.cli.lab adopt E:
    uv run python -m syncforge.interfaces.cli.lab restore E:
    uv run python -m syncforge.interfaces.cli.lab history E:
    uv run python -m syncforge.interfaces.cli.lab scan E:
    uv run python -m syncforge.interfaces.cli.lab backup C:\\Users\\me\\Documents E:

``list``, ``adopt``, ``history`` and ``scan`` never write on a drive. ``enroll`` and ``restore``
write only in the ``.syncforge`` folder of one removable drive, after a typed
confirmation. ``backup`` copies a folder of the computer to
``SyncForge Backups\\<name>`` on a recognised removable drive (confirmation the
first time). The lab keeps its own catalog (``lab-catalog.sqlite3``), separate
from the future real catalog.
"""

import argparse
import os
import sqlite3
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

import syncforge
from syncforge.application.errors import SyncForgeError
from syncforge.application.ports.volumes import DriveType, ProbedVolume, VolumeProbe
from syncforge.application.volumes.adoption import adopt_volume
from syncforge.application.volumes.enrollment import enroll_volume, read_manifest
from syncforge.application.volumes.restoration import restore_identity
from syncforge.domain.enums import IdentificationVerdict
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.paths import make_relative_path
from syncforge.domain.volumes import (
    Identification,
    ManifestCorrupted,
    ManifestReading,
    VolumeObservation,
)
from syncforge.engines.backup import BackupEngine
from syncforge.engines.scanner import Scanner
from syncforge.engines.volume_identity import identify_volumes
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import catalog_id, open_catalog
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
        lab.say(f"Backup refused: the drive is not recognised (verdict {result.verdict}).")
        return REFUSED
    if source_path.resolve().is_relative_to(Path(probed.mount_point).resolve()):
        lab.say("The source folder is on the destination drive: choose another folder.")
        return REFUSED
    name = source_path.resolve().name
    catalog = SqliteBackupCatalog(lab.catalog)
    backup_set = catalog.find_set(name)
    if backup_set is None:
        if not _confirmed(
            lab,
            f"New backup {name!r}: {source_path.resolve()} -> "
            f"{probed.mount_point}SyncForge Backups\\{name}\n"
            "Your source files are only read. Older versions are kept on the drive.",
        ):
            return FAILED
        backup_set = catalog.create_set(
            name,
            source_root=str(source_path.resolve()),
            destination_volume_id=result.volume_id,
            destination_root=make_relative_path(f"SyncForge Backups/{name}"),
            at=lab.now(),
        )
    elif backup_set.destination_volume_id != result.volume_id:
        lab.say(f"The backup {name!r} belongs to another drive.")
        return REFUSED
    source = LocalVolumeAdapter(Path(backup_set.source_root), new_volume_id(), label=name)
    engine = BackupEngine(catalog, clock=lab.now, file_system_name=probed.hints.file_system)
    report = engine.run(backup_set, source, adapter_for(probed), result)
    counts = ", ".join(
        f"{status}: {report.count(status)}"
        for status in sorted({item.status for item in report.items})
    )
    lab.say(f"Backup {report.status}. {counts or 'no file'}. {report.bytes_copied} bytes copied.")
    if report.leftovers_removed:
        lab.say(f"Removed {report.leftovers_removed} unfinished temporary file(s) of a past run.")
    if report.note:
        lab.say(report.note)
    details = [item for item in report.items if item.status != "unchanged"]
    for item in details[:SCAN_DETAILS_LIMIT]:
        reason = f" - {item.reason}" if item.reason else ""
        lab.say(f"  {item.status:<10} {item.path}{reason}")
    if len(details) > SCAN_DETAILS_LIMIT:
        lab.say(f"  ... and {len(details) - SCAN_DETAILS_LIMIT} more.")
    return OK if report.status == "completed" else FAILED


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
        case _:
            return command_backup(lab, args.source, args.drive)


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
