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
    key_suspect: bool = False
    """The drive copy was found damaged by a drive check (D04.2)."""


@dataclass(frozen=True, slots=True)
class PlannedSync:
    path: RelativePath
    action: SyncAction
    pc: SideState | None
    key: SideState | None
    base: SyncBase | None
    note: str | None = None
    moved_from: RelativePath | None = None


def _changed(base: SyncBase | None, side: SideState | None) -> str:
    if base is None:
        return "new" if side is not None else "none"
    if side is None:
        return "deleted"
    return "none" if side.sha256 == base.sha256 else "modified"


def decide(
    path: RelativePath, base: SyncBase | None, pc: SideState | None, key: SideState | None
) -> PlannedSync:
    if base is not None and base.key_suspect:
        # Damaged content is never spread to the computer: the computer's file wins.
        if pc is None:
            return PlannedSync(path, A.DELETE_ON_KEY, pc, key, base, "damaged drive copy")
        return PlannedSync(path, A.REPAIR_KEY, pc, key, base, "damaged drive copy replaced")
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


def find_moves(items: list[PlannedSync]) -> list[PlannedSync]:
    """Turn a certain deletion + new file on the same side into a rename (D07-b).

    Certain = the new file has exactly the content of the deleted one, and that
    content matches one deletion and one new file only on that side; the other
    side still holds the old path, unchanged, and nothing at the new path.
    """
    result = list(items)
    for deleted_action, new_action, move_action, side in (
        (A.DELETE_ON_KEY, A.TO_KEY, A.MOVE_ON_KEY, "pc"),
        (A.DELETE_ON_PC, A.TO_PC, A.MOVE_ON_PC, "key"),
    ):
        gone: dict[str, list[PlannedSync]] = {}
        for item in result:
            if (
                item.action is deleted_action
                and item.base is not None
                and not item.base.key_suspect
            ):
                gone.setdefault(item.base.sha256, []).append(item)
        arrived: dict[str, list[PlannedSync]] = {}
        for item in result:
            state = item.pc if side == "pc" else item.key
            other = item.key if side == "pc" else item.pc
            if item.action is new_action and item.base is None and other is None and state:
                arrived.setdefault(state.sha256, []).append(item)
        for sha, olds in gone.items():
            news = arrived.get(sha, [])
            if len(olds) != 1 or len(news) != 1:
                continue
            old, new = olds[0], news[0]
            moved = PlannedSync(
                new.path, move_action, new.pc or old.pc, new.key or old.key, old.base,
                f"moved from {old.path}", old.path,
            )  # fmt: skip
            result = [i for i in result if i is not old and i is not new] + [moved]
    return sorted(result, key=lambda i: str(i.path))
