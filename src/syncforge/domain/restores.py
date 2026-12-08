"""What a restore reads, plans and reports (D08)."""

from dataclasses import dataclass

from syncforge.domain.enums import RestoreAction, RestoreItemStatus
from syncforge.domain.paths import RelativePath


@dataclass(frozen=True, slots=True)
class RestoreRequest:
    """One file to bring back: its copy on the drive and where it goes."""

    target: RelativePath
    copy_path: RelativePath
    sha256: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class PlannedRestore:
    request: RestoreRequest
    action: RestoreAction
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class RestorePlan:
    items: tuple[PlannedRestore, ...]
    free_bytes: int
    reserve_bytes: int

    def count(self, action: RestoreAction) -> int:
        return sum(1 for item in self.items if item.action is action)

    @property
    def bytes_to_write(self) -> int:
        return sum(
            item.request.size_bytes
            for item in self.items
            if item.action in (RestoreAction.CREATE, RestoreAction.REPLACE)
        )

    @property
    def bytes_to_protect(self) -> int:
        """Upper bound: current files are assumed as large as what replaces them."""
        return sum(
            item.request.size_bytes for item in self.items if item.action is RestoreAction.REPLACE
        )

    @property
    def space_needed(self) -> int:
        return self.bytes_to_write + self.bytes_to_protect + self.reserve_bytes

    @property
    def enough_space(self) -> bool:
        return self.space_needed <= self.free_bytes


@dataclass(frozen=True, slots=True)
class RestoredItem:
    target: RelativePath
    status: RestoreItemStatus
    bytes_written: int = 0
    reason: str | None = None
    protection: RelativePath | None = None
