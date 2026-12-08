"""Contracts of the catalog (implemented with SQLite in the infrastructure layer)."""

from datetime import datetime
from typing import Protocol

from syncforge.domain.identifiers import VolumeId
from syncforge.domain.volumes import KnownVolume, SystemHints, VolumeEvent, VolumeRecord


class VolumeRegistry(Protocol):
    """The volumes SyncForge knows, and their history.

    Every method is atomic: on error, nothing is changed.
    """

    def known_volumes(self) -> tuple[KnownVolume, ...]:
        """Known volumes, for identification (sorted by enrolment date)."""
        ...

    def get(self, volume_id: VolumeId) -> VolumeRecord | None: ...

    def enrol(
        self,
        volume_id: VolumeId,
        *,
        label: str,
        hints: SystemHints,
        mount_point: str,
        at: datetime,
    ) -> None:
        """Record a newly prepared volume. Refuses an identity already known."""
        ...

    def record_seen(
        self, volume_id: VolumeId, *, label: str, mount_point: str, at: datetime
    ) -> None:
        """Note that a recognised volume is connected; records label and mount changes."""
        ...

    def record_identity_restored(
        self, volume_id: VolumeId, *, hints: SystemHints, mount_point: str, at: datetime
    ) -> None:
        """Note that a volume got its previous identity back after confirmation."""
        ...

    def events(self, volume_id: VolumeId) -> tuple[VolumeEvent, ...]:
        """History of one volume, oldest first."""
        ...
