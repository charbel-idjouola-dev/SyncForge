"""Identification of connected volumes (D05).

Pure logic: it receives what the platform observed and what the catalog knows,
and decides, for each connected volume, who it is, how sure we are and whether
writing to it is allowed. It never reads or writes a disk.

Only a ``RECOGNIZED`` volume (high confidence) may receive writes. Any doubt
suspends writes until a person confirms (D05.8).
"""

from collections import Counter
from collections.abc import Iterable

from syncforge.domain.enums import IdentificationVerdict
from syncforge.domain.identifiers import VolumeId
from syncforge.domain.volumes import (
    Identification,
    KnownVolume,
    ManifestCorrupted,
    ManifestMissing,
    ManifestUnsupported,
    ManifestValid,
    VolumeObservation,
    hints_conflict,
    hints_match,
)

V = IdentificationVerdict

__all__ = ["Identification", "hints_conflict", "hints_match", "identify_volumes"]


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
