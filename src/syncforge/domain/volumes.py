"""What SyncForge knows and observes about storage volumes (D05).

A volume is identified by the manifest SyncForge writes on it, cross-checked with
hints from the operating system. Drive letters and labels are never part of the
identity.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from syncforge.domain.errors import InvalidEntityStateError
from syncforge.domain.identifiers import VolumeId


@dataclass(frozen=True, slots=True)
class SystemHints:
    """Facts reported by the operating system. ``None`` means unknown."""

    volume_serial: str | None = None
    file_system: str | None = None
    capacity_bytes: int | None = None

    def __post_init__(self) -> None:
        if self.capacity_bytes is not None and self.capacity_bytes < 0:
            raise InvalidEntityStateError("A capacity cannot be negative.")
        if self.volume_serial == "" or self.file_system == "":
            raise InvalidEntityStateError("Use None, not an empty string, for an unknown hint.")


@dataclass(frozen=True, slots=True)
class VolumeManifest:
    """Content of ``.syncforge/volume.json``."""

    volume_id: VolumeId
    created_at: datetime
    application_version: str
    catalog_id: UUID | None
    recorded_hints: SystemHints

    def __post_init__(self) -> None:
        if self.created_at.utcoffset() is None:
            raise InvalidEntityStateError("The creation date must include a time zone.")
        if not self.application_version:
            raise InvalidEntityStateError("The application version is required.")


# ----- Result of reading a manifest -----------------------------------------------


@dataclass(frozen=True, slots=True)
class ManifestValid:
    manifest: VolumeManifest


@dataclass(frozen=True, slots=True)
class ManifestMissing:
    pass


@dataclass(frozen=True, slots=True)
class ManifestCorrupted:
    reason: str


@dataclass(frozen=True, slots=True)
class ManifestUnsupported:
    schema_version: int


type ManifestReading = ManifestValid | ManifestMissing | ManifestCorrupted | ManifestUnsupported


@dataclass(frozen=True, slots=True)
class KnownVolume:
    """A volume recorded in the catalog."""

    volume_id: VolumeId
    label: str
    recorded_hints: SystemHints


@dataclass(frozen=True, slots=True)
class VolumeObservation:
    """One volume currently connected, as seen by the platform probe."""

    mount_point: str
    label: str | None
    hints: SystemHints
    manifest: ManifestReading
