"""Contract for the catalog side of retention and clean-up (D03)."""

from datetime import datetime
from typing import Protocol

from syncforge.domain.identifiers import VolumeId
from syncforge.domain.retention import StoredVersion


class RetentionCatalog(Protocol):
    def stored_versions(self, volume_id: VolumeId) -> list[StoredVersion]:
        """Every available copy on a volume, with its current and protected flags."""
        ...

    def record_deletion(
        self, volume_id: VolumeId, copy: StoredVersion, *, at: datetime, reason: str
    ) -> None:
        """Forget a deleted copy and log the deletion, in one transaction.

        Refused if the copy is no longer available, or became current or protected.
        """
        ...
