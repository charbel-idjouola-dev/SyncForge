"""Catalog side of the integrity check of a volume (D04.2)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from syncforge.domain.enums import CopyCheck
from syncforge.domain.identifiers import StoredCopyId, VolumeId
from syncforge.domain.paths import RelativePath


@dataclass(frozen=True, slots=True)
class CopyToCheck:
    copy_id: StoredCopyId
    path: RelativePath
    sha256: str
    size_bytes: int


class IntegrityCatalog(Protocol):
    def copies_to_check(self, volume_id: VolumeId) -> list[CopyToCheck]:
        """Every copy the catalog places on the volume, whatever its last known state."""
        ...

    def record_checks(
        self,
        volume_id: VolumeId,
        results: Sequence[tuple[CopyToCheck, CopyCheck]],
        *,
        started_at: datetime,
        finished_at: datetime,
    ) -> None:
        """Copy states and the verification summary, in one transaction."""
        ...
