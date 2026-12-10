"""Catalog side of two-way synchronisation (D02.4, D02.6)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from syncforge.domain.enums import ConflictChoice, SyncAction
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


@dataclass(frozen=True, slots=True)
class KeptCopy:
    """An old drive copy kept by a synchronisation: in SyncForge Versions (replaced)
    or SyncForge Trash (deleted on the computer)."""

    id: UUID
    path: RelativePath
    """Logical path in the pair."""
    copy_path: RelativePath
    """Where it is on the drive, from its root."""
    sha256: str
    size_bytes: int
    kind: str
    """``version`` or ``trash``."""
    kept_at: datetime


@dataclass(frozen=True, slots=True)
class SyncRunItem:
    """What one synchronisation run did with one path, kept for the history."""

    path: RelativePath
    action: SyncAction
    done: bool
    note: str | None = None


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

    def mark_key_suspect(self, pair_id: SyncPairId, path: RelativePath) -> None: ...

    def record_kept(self, pair_id: SyncPairId, copy: KeptCopy) -> None: ...

    def kept(self, pair_id: SyncPairId) -> list[KeptCopy]: ...

    def mark_kept_deleted(self, kept_id: UUID, *, at: datetime) -> None: ...

    def begin_run(self, pair_id: SyncPairId, *, at: datetime) -> UUID:
        """Open the journal of a run; a run left open by a crash is closed as failed."""
        ...

    def finish_run(
        self,
        run_id: UUID,
        *,
        status: str,
        items: Sequence[SyncRunItem],
        bytes_copied: int,
        note: str | None,
        at: datetime,
    ) -> None: ...
