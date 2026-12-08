"""What the Supports page shows about each drive (UI-08, UI-09, D09.2). Reads only.

Every judgement is made here: how sure SyncForge is about a connected drive, what
it holds, what a clean-up would free under the retention rules (D03), whether the
file system limits the size of a file. The interface only displays it.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from syncforge.domain.enums import SetPolicy, SpaceLevel
from syncforge.domain.paths import RelativePath
from syncforge.domain.retention import StoredVersion, plan_cleanup, space_level
from syncforge.domain.volumes import FAT32_MAX_FILE_BYTES


class Connection(StrEnum):
    RECOGNISED = "recognised"
    """Connected and recognised with certainty: SyncForge may write on it."""
    UNCERTAIN = "uncertain"
    """Connected, but its identity is not certain: SyncForge writes nothing on it (D05.8)."""
    AWAY = "away"
    """Not connected."""


@dataclass(frozen=True, slots=True)
class LastCheck:
    at: datetime
    verified: int
    damaged: int
    missing: int


@dataclass(frozen=True, slots=True)
class FolderOnDrive:
    """A followed folder whose copies are on the drive."""

    name: str
    policy: SetPolicy
    root: RelativePath
    """Its folder on the drive."""


@dataclass(frozen=True, slots=True)
class FolderContent:
    folder: FolderOnDrive
    files: int
    """Current files (their latest version)."""
    bytes: int


@dataclass(frozen=True, slots=True)
class DriveRecord:
    """What the catalog and the probe say about one drive of the catalog."""

    label: str
    connection: Connection
    mount_point: str | None
    file_system: str | None
    capacity_bytes: int | None
    free_bytes: int | None
    enrolled_at: datetime
    last_seen_at: datetime | None
    last_check: LastCheck | None
    check_every: timedelta | None
    problems: tuple[tuple[str, str], ...]
    """(path, ``suspect`` or ``missing``) of every copy last found damaged or missing."""


@dataclass(frozen=True, slots=True)
class DriveDetail:
    record: DriveRecord
    space: SpaceLevel | None
    used_bytes: int | None
    contents: tuple[FolderContent, ...]
    old_versions: int
    """Older versions and copies put aside (versions folder, trash), all kept for now."""
    old_bytes: int
    protected_versions: int
    cleanup_copies: int
    """Old versions the retention rules allow to delete today (D03-b)."""
    cleanup_bytes: int
    max_file_bytes: int | None
    """Largest file the drive accepts, when its file system limits it."""


@dataclass(frozen=True, slots=True)
class OtherDrive:
    """A connected drive that is not one of SyncForge's."""

    mount_point: str
    label: str | None
    capacity_bytes: int | None


@dataclass(frozen=True, slots=True)
class DrivesView:
    drives: tuple[DriveDetail, ...]
    others: tuple[OtherDrive, ...]


def _inside(path: RelativePath, root: RelativePath) -> bool:
    return str(path).startswith(f"{root}/")


def describe_drive(
    record: DriveRecord,
    folders: Iterable[FolderOnDrive],
    versions: Iterable[StoredVersion],
    *,
    now: datetime,
) -> DriveDetail:
    copies = list(versions)
    contents: list[FolderContent] = []
    for folder in sorted(folders, key=lambda f: f.name.casefold()):
        mine = [c for c in copies if c.current and _inside(c.path, folder.root)]
        contents.append(FolderContent(folder, len(mine), sum(c.size_bytes for c in mine)))
    old = [c for c in copies if not c.current]
    plan = plan_cleanup(copies, now=now)
    used: int | None = None
    space: SpaceLevel | None = None
    capacity, free = record.capacity_bytes, record.free_bytes
    if record.connection is not Connection.AWAY and capacity and free is not None:
        used = capacity - free
        space = space_level(used, capacity)
    fat32 = (record.file_system or "").casefold() == "fat32"
    return DriveDetail(
        record=record,
        space=space,
        used_bytes=used,
        contents=tuple(contents),
        old_versions=len(old),
        old_bytes=sum(c.size_bytes for c in old),
        protected_versions=sum(1 for c in copies if c.protected),
        cleanup_copies=len(plan.copies),
        cleanup_bytes=plan.freed_bytes,
        max_file_bytes=FAT32_MAX_FILE_BYTES if fat32 else None,
    )
