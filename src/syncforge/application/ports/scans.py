"""Catalog contract used by the scanner."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Protocol

from syncforge.domain.enums import ScanStatus
from syncforge.domain.identifiers import ScanId, VolumeId
from syncforge.domain.paths import RelativePath
from syncforge.domain.scans import FileObservation, NewVersion


class ScanCatalog(Protocol):
    def begin_scan(self, volume_id: VolumeId, root: RelativePath, *, at: datetime) -> ScanId:
        """Record a running scan. Older running scans of the same place become interrupted."""
        ...

    def reference(
        self, volume_id: VolumeId, root: RelativePath
    ) -> Mapping[RelativePath, FileObservation]:
        """Observations of the last completed scan of this place (empty if none)."""
        ...

    def finish_scan(
        self,
        scan_id: ScanId,
        *,
        status: ScanStatus,
        observations: Sequence[FileObservation],
        new_versions: Sequence[NewVersion],
        at: datetime,
    ) -> None:
        """Store everything in one transaction: all or nothing."""
        ...
