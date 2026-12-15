"""What the Supports page shows about each drive (UI-08, UI-09, D09.2), and its actions (09 j).

Every judgement is made here: how sure SyncForge is about a connected drive, what
it holds, what a clean-up would free under the retention rules (D03), whether the
file system limits the size of a file. The interface only displays it.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

from syncforge.domain.enums import SetPolicy, SpaceLevel
from syncforge.domain.identifiers import VolumeId
from syncforge.domain.paths import RelativePath
from syncforge.domain.retention import (
    DEFAULT_POLICY,
    RetentionPolicy,
    StoredVersion,
    plan_cleanup,
    space_level,
)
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

    volume_id: VolumeId
    label: str
    """The name chosen in SyncForge if any, otherwise the label read from the drive."""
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
    policy: RetentionPolicy = DEFAULT_POLICY,
) -> DriveDetail:
    copies = list(versions)
    contents: list[FolderContent] = []
    for folder in sorted(folders, key=lambda f: f.name.casefold()):
        mine = [c for c in copies if c.current and _inside(c.path, folder.root)]
        contents.append(FolderContent(folder, len(mine), sum(c.size_bytes for c in mine)))
    old = [c for c in copies if not c.current]
    plan = plan_cleanup(copies, now=now, policy=policy)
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


# ----- Actions on one drive (09 j, D09-d) ---------------------------------------------

NAME_MAX = 40

CHECK_CHOICES: tuple[tuple[str, timedelta | None], ...] = (
    ("Chaque jour", timedelta(days=1)),
    ("Chaque semaine", timedelta(days=7)),
    ("Chaque mois", timedelta(days=30)),
    ("Jamais", None),
)
"""Automatic check of a drive; once a week is the default (D07-d)."""


def drive_name(text: str, others: Iterable[str]) -> str:
    """The name as stored, or ``ValueError`` with the reason, in French."""
    name = " ".join(text.split())
    if not name:
        raise ValueError("Le nom ne peut pas être vide.")
    if len(name) > NAME_MAX:
        raise ValueError(f"Le nom ne peut pas dépasser {NAME_MAX} caractères.")
    if any(not character.isprintable() for character in name):
        raise ValueError("Le nom contient un caractère invisible.")
    if name.casefold() in {other.casefold() for other in others}:
        raise ValueError(f"Un autre support s'appelle déjà « {name} ».")
    return name


@dataclass(frozen=True, slots=True)
class CheckOutcome:
    """What "Vérifier maintenant" found. Nothing on the drive was changed."""

    label: str
    verified: int
    damaged: tuple[str, ...]
    missing: tuple[str, ...]
    edited: int
    """Two-way files edited on the drive since the last synchronisation (left to it)."""
    bytes_read: int
    cancelled: bool
    recovery_problem: str | None

    @property
    def healthy(self) -> bool:
        return not self.cancelled and not self.damaged and not self.missing


@dataclass(frozen=True, slots=True)
class CleanupLine:
    copy_id: UUID
    path: str
    backed_up_at: datetime
    size_bytes: int


@dataclass(frozen=True, slots=True)
class CleanupPreview:
    """The old versions the rules allow to delete today, oldest first (D03-b)."""

    label: str
    lines: tuple[CleanupLine, ...]
    free_bytes: int

    @property
    def freed_bytes(self) -> int:
        return sum(line.size_bytes for line in self.lines)


@dataclass(frozen=True, slots=True)
class CleanupOutcome:
    label: str
    deleted: int
    freed_bytes: int
    kept: tuple[tuple[str, str], ...]
    """(path, reason) of the versions that were not deleted after all."""
    unrecorded: tuple[tuple[str, str], ...]
    """Deleted from the drive, but not recorded in the catalog (said, never hidden)."""
    recovery_problem: str | None
