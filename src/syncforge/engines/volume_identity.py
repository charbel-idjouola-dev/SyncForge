"""Identification of connected volumes (D05).

Pure logic: it receives what the platform observed and what the catalog knows,
and decides, for each connected volume, who it is, how sure we are and whether
writing to it is allowed. It never reads or writes a disk.

Only a ``RECOGNIZED`` volume (high confidence) may receive writes. Any doubt
suspends writes until a person confirms (D05.8).
"""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from syncforge.domain.enums import Confidence, IdentificationVerdict, VolumeState
from syncforge.domain.identifiers import VolumeId
from syncforge.domain.volumes import (
    KnownVolume,
    ManifestCorrupted,
    ManifestMissing,
    ManifestUnsupported,
    ManifestValid,
    SystemHints,
    VolumeObservation,
)

V = IdentificationVerdict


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
            case V.RECOGNIZED:
                return Confidence.HIGH
            case V.HINTS_CHANGED | V.UNKNOWN_MANIFEST | V.HINTS_MATCH:
                return Confidence.MEDIUM
            case _:
                return Confidence.LOW

    @property
    def state(self) -> VolumeState:
        match self.verdict:
            case V.RECOGNIZED:
                return VolumeState.ONLINE
            case V.DUPLICATE | V.CORRUPTED | V.AMBIGUOUS:
                return VolumeState.IDENTITY_AMBIGUOUS
            case V.UNSUPPORTED:
                return VolumeState.READ_ONLY
            case _:
                return VolumeState.IDENTIFICATION_PENDING

    @property
    def writes_allowed(self) -> bool:
        return self.verdict is V.RECOGNIZED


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


def _identify_one(
    observation: VolumeObservation,
    known: dict[VolumeId, KnownVolume],
    duplicated: set[VolumeId],
) -> Identification:
    def result(
        verdict: IdentificationVerdict,
        reason: str,
        volume_id: VolumeId | None = None,
        candidates: tuple[VolumeId, ...] = (),
    ) -> Identification:
        return Identification(observation, verdict, volume_id, candidates, reason)

    match observation.manifest:
        case ManifestCorrupted(reason=reason):
            return result(V.CORRUPTED, f"The manifest is damaged: {reason}")
        case ManifestUnsupported(schema_version=version):
            return result(
                V.UNSUPPORTED,
                f"The manifest uses format version {version}, newer than this application.",
            )
        case ManifestValid(manifest=manifest):
            volume_id = manifest.volume_id
            if volume_id in duplicated:
                return result(
                    V.DUPLICATE,
                    "Another connected volume carries the same identity (clone?).",
                    volume_id,
                )
            record = known.get(volume_id)
            if record is None:
                return result(
                    V.UNKNOWN_MANIFEST,
                    "This volume was prepared by SyncForge but is not in this catalog.",
                    volume_id,
                )
            conflicts = hints_conflict(record.recorded_hints, observation.hints)
            if conflicts:
                return result(
                    V.HINTS_CHANGED,
                    "The manifest is known but these facts changed: " + ", ".join(conflicts) + ".",
                    volume_id,
                    (volume_id,),
                )
            return result(V.RECOGNIZED, "Manifest and system facts agree.", volume_id)
        case ManifestMissing():
            matches = tuple(
                record.volume_id
                for record in known.values()
                if hints_match(record.recorded_hints, observation.hints)
            )
            if len(matches) == 1:
                return result(
                    V.HINTS_MATCH,
                    "No manifest, but the system facts match a known volume (manifest deleted?).",
                    candidates=matches,
                )
            if matches:
                return result(
                    V.AMBIGUOUS,
                    "No manifest, and the system facts match several known volumes.",
                    candidates=matches,
                )
            return result(V.NEW_VOLUME, "This volume has never been prepared by SyncForge.")


def identify_volumes(
    observations: Iterable[VolumeObservation],
    known: Iterable[KnownVolume],
) -> tuple[Identification, ...]:
    """Identify every connected volume, in the order given."""
    observed = tuple(observations)
    catalog = {record.volume_id: record for record in known}
    counts = Counter(
        item.manifest.manifest.volume_id
        for item in observed
        if isinstance(item.manifest, ManifestValid)
    )
    duplicated = {volume_id for volume_id, count in counts.items() if count > 1}
    return tuple(_identify_one(item, catalog, duplicated) for item in observed)
