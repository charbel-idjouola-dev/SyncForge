"""Catalog side of two-way synchronisation (D02.4, D02.6)."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from syncforge.domain.enums import ConflictChoice
from syncforge.domain.identifiers import SyncPairId, VolumeId
from syncforge.domain.paths import RelativePath
from syncforge.domain.sync import SyncBase, SyncConflict


@dataclass(frozen=True, slots=True)
class SyncPair:
    id: SyncPairId
    name: str
    pc_root: str
    volume_id: VolumeId
    key_root: RelativePath


class SyncCatalog(Protocol):
    def base(self, pair_id: SyncPairId) -> dict[RelativePath, SyncBase]: ...

    def set_base(self, pair_id: SyncPairId, entry: SyncBase, *, at: datetime) -> None: ...

    def remove_base(self, pair_id: SyncPairId, path: RelativePath) -> None: ...

    def open_conflicts(self, pair_id: SyncPairId) -> dict[RelativePath, SyncConflict]: ...

    def open_conflict(self, pair_id: SyncPairId, conflict: SyncConflict, *, at: datetime) -> None:
        """Record a conflict, or update the contents of the one already open on the path."""
        ...

    def close_conflict(
        self,
        pair_id: SyncPairId,
        path: RelativePath,
        resolution: ConflictChoice | None,
        *,
        at: datetime,
    ) -> None:
        """``None``: the conflict disappeared by itself (superseded)."""
        ...
