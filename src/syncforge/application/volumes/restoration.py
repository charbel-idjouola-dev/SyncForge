"""Giving a volume back its previous identity after its manifest was deleted.

Only allowed when identification found exactly one candidate from the system
facts (``HINTS_MATCH``) and a person confirmed it. The manifest is rewritten
with the previous identity, read back and checked, then the catalog records an
``identity_restored`` event. A volume with any manifest is never touched.
"""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from syncforge.application.errors import InvalidOperationError
from syncforge.application.ports.catalog import VolumeRegistry
from syncforge.application.ports.filesystem import FileSystem
from syncforge.application.volumes.enrollment import enroll_volume, read_manifest
from syncforge.domain.enums import IdentificationVerdict
from syncforge.domain.identifiers import VolumeId
from syncforge.domain.volumes import Identification, ManifestMissing, VolumeManifest


def restore_identity(
    fs: FileSystem,
    identification: Identification,
    registry: VolumeRegistry,
    *,
    confirmed_identity: VolumeId,
    now: Callable[[], datetime],
    application_version: str,
    catalog_id: UUID | None,
) -> VolumeManifest:
    if identification.verdict is not IdentificationVerdict.HINTS_MATCH:
        raise InvalidOperationError(
            "An identity can only be restored on a volume whose manifest is missing "
            "and whose system facts match exactly one known volume."
        )
    if identification.candidates != (confirmed_identity,):
        raise InvalidOperationError("The confirmed identity is not the candidate found.")
    if registry.get(confirmed_identity) is None:
        raise InvalidOperationError("The confirmed identity is not in the catalog.")
    if not isinstance(read_manifest(fs), ManifestMissing):
        raise InvalidOperationError("The volume changed since it was identified.")
    hints = identification.observation.hints
    manifest = enroll_volume(
        fs,
        hints,
        now=now,
        application_version=application_version,
        catalog_id=catalog_id,
        volume_id=confirmed_identity,
    )
    registry.record_identity_restored(
        confirmed_identity,
        hints=hints,
        mount_point=identification.observation.mount_point,
        at=manifest.created_at,
    )
    return manifest
