"""Adopting a volume prepared by SyncForge but unknown to this catalog (D08.5).

This happens when the catalog was lost or rebuilt: the volume still carries a
valid manifest. After a person confirms, the catalog records the volume with the
identity written in its manifest. Nothing is written on the volume.
"""

from datetime import datetime

from syncforge.application.errors import InvalidOperationError
from syncforge.application.ports.catalog import VolumeRegistry
from syncforge.application.ports.filesystem import FileSystem
from syncforge.application.volumes.enrollment import read_manifest
from syncforge.domain.enums import IdentificationVerdict
from syncforge.domain.identifiers import VolumeId
from syncforge.domain.volumes import Identification, ManifestValid, hints_conflict


def adopt_volume(
    fs: FileSystem,
    identification: Identification,
    registry: VolumeRegistry,
    *,
    at: datetime,
) -> VolumeId:
    if identification.verdict is not IdentificationVerdict.UNKNOWN_MANIFEST:
        raise InvalidOperationError(
            "Only a volume with a valid manifest unknown to this catalog can be adopted."
        )
    reading = read_manifest(fs)
    if not isinstance(reading, ManifestValid) or (
        reading.manifest.volume_id != identification.volume_id
    ):
        raise InvalidOperationError("The volume changed since it was identified.")
    observation = identification.observation
    conflicts = hints_conflict(reading.manifest.recorded_hints, observation.hints)
    if conflicts:
        raise InvalidOperationError(
            "The manifest does not match this volume (" + ", ".join(conflicts) + "): "
            "it may have been copied from another drive."
        )
    volume_id = reading.manifest.volume_id
    registry.enrol(
        volume_id,
        label=observation.label or "",
        hints=observation.hints,
        mount_point=observation.mount_point,
        at=at,
    )
    return volume_id
