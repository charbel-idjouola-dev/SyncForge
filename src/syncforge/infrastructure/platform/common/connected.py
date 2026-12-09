"""The drives connected right now, each with its identification (D05)."""

import sqlite3
from datetime import datetime
from pathlib import Path

import syncforge
from syncforge.application.errors import SyncForgeError
from syncforge.application.ports.volumes import ProbedVolume, VolumeProbe
from syncforge.application.volumes.enrollment import read_manifest
from syncforge.application.volumes.recovery_files import (
    encode_recovery_manifest,
    write_recovery_files,
)
from syncforge.domain.identifiers import VolumeId, new_volume_id
from syncforge.domain.volumes import (
    Identification,
    KnownVolume,
    ManifestCorrupted,
    ManifestReading,
    VolumeObservation,
)
from syncforge.engines.volume_identity import identify_volumes
from syncforge.infrastructure.catalog.recovery import SqliteRecoveryReader
from syncforge.infrastructure.catalog.sync import SqliteSyncCatalog
from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter
from syncforge.infrastructure.recovery import tool_source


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


def identify_connected(
    probe: VolumeProbe, known: tuple[KnownVolume, ...]
) -> list[tuple[ProbedVolume, Identification]]:
    """Every ready volume and what SyncForge makes of it. Reads only."""
    volumes = probe.list_volumes()
    results = identify_volumes([observe(v) for v in volumes], known)
    return list(zip(volumes, results, strict=True))


def refresh_recovery_files(
    db: sqlite3.Connection, probed: ProbedVolume, volume_id: VolumeId, now: datetime
) -> str | None:
    """Rewrite .syncforge/recovery on the drive (D08.5). Returns the problem, if any."""
    try:
        manifest = encode_recovery_manifest(
            volume_id=volume_id,
            generated_at=now,
            application_version=syncforge.__version__,
            sets=[
                *SqliteRecoveryReader(db).sets_on(volume_id),
                *SqliteSyncCatalog(db).recovery_sets(volume_id),
            ],
        )
        write_recovery_files(adapter_for(probed), manifest=manifest, tool_source=tool_source())
    except SyncForgeError as error:
        return error.message
    return None
