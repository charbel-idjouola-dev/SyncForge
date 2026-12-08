"""Volume identity lab (milestone 02): try identification on real drives.

Usage (Windows)::

    uv run python -m syncforge.interfaces.cli.lab list
    uv run python -m syncforge.interfaces.cli.lab enroll E:

``list`` only reads. ``enroll`` writes ``.syncforge\\volume.json`` on one
removable drive after a typed confirmation, and records the drive in a small lab
catalog (a JSON file standing in for the SQLite catalog of milestone 03).
"""

import argparse
import json
import os
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO, cast
from uuid import UUID

import syncforge
from syncforge.application.errors import SyncForgeError
from syncforge.application.ports.volumes import DriveType, ProbedVolume, VolumeProbe
from syncforge.application.volumes.enrollment import enroll_volume, read_manifest
from syncforge.domain.identifiers import VolumeId, new_volume_id
from syncforge.domain.volumes import (
    KnownVolume,
    ManifestCorrupted,
    ManifestReading,
    SystemHints,
    VolumeObservation,
)
from syncforge.engines.volume_identity import Identification, identify_volumes
from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter


def default_catalog_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "SyncForge" / "lab-known-volumes.json"


def load_catalog(path: Path) -> list[KnownVolume]:
    if not path.exists():
        return []
    records = cast(list[dict[str, Any]], json.loads(path.read_text(encoding="utf-8")))
    return [
        KnownVolume(
            volume_id=VolumeId(UUID(record["volume_id"])),
            label=record["label"],
            recorded_hints=SystemHints(**record["recorded_hints"]),
        )
        for record in records
    ]


def save_catalog(path: Path, volumes: Sequence[KnownVolume]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    records = [
        {
            "volume_id": str(volume.volume_id),
            "label": volume.label,
            "recorded_hints": {
                "volume_serial": volume.recorded_hints.volume_serial,
                "file_system": volume.recorded_hints.file_system,
                "capacity_bytes": volume.recorded_hints.capacity_bytes,
            },
        }
        for volume in volumes
    ]
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def adapter_for(probed: ProbedVolume) -> LocalVolumeAdapter:
    # The adapter's own identifier is irrelevant here: only files are read.
    return LocalVolumeAdapter(
        Path(probed.mount_point), new_volume_id(), label=probed.label or probed.mount_point
    )


def observe(volumes: Sequence[ProbedVolume]) -> list[VolumeObservation]:
    observations: list[VolumeObservation] = []
    for probed in volumes:
        manifest: ManifestReading
        try:
            manifest = read_manifest(adapter_for(probed))
        except SyncForgeError as error:
            manifest = ManifestCorrupted(f"Could not read the manifest: {error.message}")
        observations.append(
            VolumeObservation(probed.mount_point, probed.label, probed.hints, manifest)
        )
    return observations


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
    for candidate in result.candidates:
        if candidate != result.volume_id:
            lines.append(f"    could be: {candidate}")
    return "\n".join(lines)


def command_list(probe: VolumeProbe, catalog_path: Path, out: TextIO) -> int:
    volumes = probe.list_volumes()
    results = identify_volumes(observe(volumes), load_catalog(catalog_path))
    for result, probed in zip(results, volumes, strict=True):
        print(describe(result, probed), file=out)
    print(f"{len(volumes)} volume(s). Lab catalog: {catalog_path}", file=out)
    return 0


def command_enroll(
    probe: VolumeProbe,
    catalog_path: Path,
    target: str,
    *,
    confirm: Callable[[str], str],
    out: TextIO,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    wanted = target.rstrip("\\/").upper()
    matches = [v for v in probe.list_volumes() if v.mount_point.rstrip("\\/").upper() == wanted]
    if not matches:
        print(f"No ready volume at {target}.", file=out)
        return 2
    probed = matches[0]
    if probed.drive_type is not DriveType.REMOVABLE:
        print("The lab only prepares removable drives (USB keys).", file=out)
        return 2
    if probed.read_only:
        print("This drive is read-only.", file=out)
        return 2
    print(
        f"SyncForge will create the folder .syncforge on {probed.mount_point} "
        f"({probed.label or 'no label'}). Your files are not touched.",
        file=out,
    )
    if confirm("Type YES to continue: ").strip() != "YES":
        print("Cancelled. Nothing was written.", file=out)
        return 1
    try:
        manifest = enroll_volume(
            adapter_for(probed),
            probed.hints,
            now=now,
            application_version=syncforge.__version__,
        )
    except SyncForgeError as error:
        print(f"Refused: {error.message}", file=out)
        return 1
    catalog = load_catalog(catalog_path)
    catalog.append(KnownVolume(manifest.volume_id, probed.label or "", probed.hints))
    save_catalog(catalog_path, catalog)
    print(f"Prepared. Identity: {manifest.volume_id}", file=out)
    return 0


def default_probe() -> VolumeProbe:
    if sys.platform != "win32":
        raise SystemExit("The volume lab runs on Windows only.")
    from syncforge.infrastructure.platform.windows.probe import WindowsVolumeProbe

    return WindowsVolumeProbe()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="syncforge-lab", description="SyncForge volume identity lab."
    )
    parser.add_argument("--catalog", type=Path, default=None, help="lab catalog file")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="identify every connected volume (read only)")
    enroll = commands.add_parser("enroll", help="prepare a removable drive")
    enroll.add_argument("drive", help="for example E:")
    args = parser.parse_args(argv)
    catalog_path: Path = args.catalog or default_catalog_path()
    probe = default_probe()
    if args.command == "list":
        return command_list(probe, catalog_path, sys.stdout)
    return command_enroll(probe, catalog_path, args.drive, confirm=input, out=sys.stdout)


if __name__ == "__main__":
    raise SystemExit(main())
