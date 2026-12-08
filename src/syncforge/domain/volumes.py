"""What SyncForge knows and observes about storage volumes (D05).

A volume is identified by the manifest SyncForge writes on it, cross-checked with
hints from the operating system. Drive letters and labels are never part of the
identity.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from syncforge.domain.enums import (
    Confidence,
    IdentificationVerdict,
    VolumeEventKind,
    VolumeState,
)
from syncforge.domain.errors import InvalidEntityStateError
from syncforge.domain.identifiers import VolumeId

FAT32_MAX_FILE_BYTES = 4 * 1024**3 - 1
"""Largest file a FAT32 volume can hold."""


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


@dataclass(frozen=True, slots=True)
class VolumeRecord:
    """Everything the catalog remembers about one volume."""

    volume_id: VolumeId
    label: str
    state: VolumeState
    recorded_hints: SystemHints
    enrolled_at: datetime
    last_seen_at: datetime | None
    last_mount_point: str | None

    def as_known(self) -> KnownVolume:
        return KnownVolume(self.volume_id, self.label, self.recorded_hints)


@dataclass(frozen=True, slots=True)
class VolumeEvent:
    """One entry of a volume's append-only history."""

    kind: VolumeEventKind
    occurred_at: datetime
    details: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class Identification:
    observation: VolumeObservation
    verdict: IdentificationVerdict
    volume_id: VolumeId | None
    """The identity found or claimed; ``None`` when there is no candidate."""
    candidates: tuple[VolumeId, ...]
    """Known volumes this one could be, when the identity is not certain."""
    reason: str

    @property
    def confidence(self) -> Confidence:
        match self.verdict:
            case IdentificationVerdict.RECOGNIZED:
                return Confidence.HIGH
            case (
                IdentificationVerdict.HINTS_CHANGED
                | IdentificationVerdict.UNKNOWN_MANIFEST
                | IdentificationVerdict.HINTS_MATCH
            ):
                return Confidence.MEDIUM
            case _:
                return Confidence.LOW

    @property
    def state(self) -> VolumeState:
        match self.verdict:
            case IdentificationVerdict.RECOGNIZED:
                return VolumeState.ONLINE
            case (
                IdentificationVerdict.DUPLICATE
                | IdentificationVerdict.CORRUPTED
                | IdentificationVerdict.AMBIGUOUS
            ):
                return VolumeState.IDENTITY_AMBIGUOUS
            case IdentificationVerdict.UNSUPPORTED:
                return VolumeState.READ_ONLY
            case _:
                return VolumeState.IDENTIFICATION_PENDING

    @property
    def writes_allowed(self) -> bool:
        return self.verdict is IdentificationVerdict.RECOGNIZED


def _same_file_system(a: str, b: str) -> bool:
    return a.casefold() == b.casefold()


def hints_conflict(recorded: SystemHints, observed: SystemHints) -> tuple[str, ...]:
    """Names of the hints known on both sides that differ."""
    conflicts: list[str] = []
    if (
        recorded.volume_serial is not None
        and observed.volume_serial is not None
        and recorded.volume_serial.casefold() != observed.volume_serial.casefold()
    ):
        conflicts.append("volume serial")
    if (
        recorded.file_system is not None
        and observed.file_system is not None
        and not _same_file_system(recorded.file_system, observed.file_system)
    ):
        conflicts.append("file system")
    if (
        recorded.capacity_bytes is not None
        and observed.capacity_bytes is not None
        and recorded.capacity_bytes != observed.capacity_bytes
    ):
        conflicts.append("capacity")
    return tuple(conflicts)


def hints_match(recorded: SystemHints, observed: SystemHints) -> bool:
    """A volume without manifest matches a known one: same serial, nothing else differs."""
    if recorded.volume_serial is None or observed.volume_serial is None:
        return False
    return not hints_conflict(recorded, observed)
