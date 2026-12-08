"""The drives connected right now, each with its identification (D05)."""

from pathlib import Path

from syncforge.application.errors import SyncForgeError
from syncforge.application.ports.volumes import ProbedVolume, VolumeProbe
from syncforge.application.volumes.enrollment import read_manifest
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.volumes import (
    Identification,
    KnownVolume,
    ManifestCorrupted,
    ManifestReading,
    VolumeObservation,
)
from syncforge.engines.volume_identity import identify_volumes
from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter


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
