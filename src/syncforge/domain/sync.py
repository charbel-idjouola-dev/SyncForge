"""Two-way synchronisation between a computer folder and a drive (D02.4, D02.6).

Each followed path has a **base**: the content both sides had after the last
synchronisation. A side has changed when its content differs from the base;
the decision never depends on modification dates (D02.4).
"""

from dataclasses import dataclass

from syncforge.domain.enums import SyncAction
from syncforge.domain.paths import RelativePath

A = SyncAction


@dataclass(frozen=True, slots=True)
class SideState:
    """One side of a path as seen now: size, time and content."""

    size_bytes: int
    modified_time_ns: int | None
    sha256: str


@dataclass(frozen=True, slots=True)
class SyncBase:
    """State of a path after the last synchronisation, on both sides."""

    path: RelativePath
    sha256: str
    pc_size_bytes: int
    pc_modified_time_ns: int | None
    key_size_bytes: int
    key_modified_time_ns: int | None


@dataclass(frozen=True, slots=True)
class PlannedSync:
    path: RelativePath
    action: SyncAction
    pc: SideState | None
    key: SideState | None
    base: SyncBase | None
    note: str | None = None


def _changed(base: SyncBase | None, side: SideState | None) -> str:
    if base is None:
        return "new" if side is not None else "none"
    if side is None:
        return "deleted"
    return "none" if side.sha256 == base.sha256 else "modified"


def decide(
    path: RelativePath, base: SyncBase | None, pc: SideState | None, key: SideState | None
) -> PlannedSync:
    pc_change, key_change = _changed(base, pc), _changed(base, key)

    def plan(action: SyncAction, note: str | None = None) -> PlannedSync:
        return PlannedSync(path, action, pc, key, base, note)

    if pc_change == "none" and key_change == "none":
        return plan(A.NONE)
    if pc_change == "deleted" and key_change == "deleted":
        return plan(A.FORGET)
    if pc is not None and key is not None and pc_change != "none" and key_change != "none":
        if pc.sha256 == key.sha256:
            return plan(A.CONVERGED)
        return plan(A.CONFLICT, "changed differently on the computer and on the drive")
    if pc_change in ("new", "modified"):
        note = (
            "deleted on the drive, modified on the computer: kept"
            if key_change == "deleted"
            else None
        )
        return plan(A.TO_KEY, note)
    if key_change in ("new", "modified"):
        note = (
            "deleted on the computer, modified on the drive: kept"
            if pc_change == "deleted"
            else None
        )
        return plan(A.TO_PC, note)
    if pc_change == "deleted":
        return plan(A.DELETE_ON_KEY)
    return plan(A.DELETE_ON_PC)


@dataclass(frozen=True, slots=True)
class SyncPlan:
    items: tuple[PlannedSync, ...]
    unreadable: tuple[tuple[RelativePath, str], ...] = ()

    def of(self, *actions: SyncAction) -> list[PlannedSync]:
        return [item for item in self.items if item.action in actions]


@dataclass(frozen=True, slots=True)
class SyncConflict:
    path: RelativePath
    pc_sha256: str
    key_sha256: str
