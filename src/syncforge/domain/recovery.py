"""What a drive must tell about itself to be recovered without SyncForge (D08.5)."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from syncforge.domain.enums import SetPolicy
from syncforge.domain.paths import RelativePath


class CopyKind(StrEnum):
    CURRENT = "current"
    VERSION = "version"
    TRASH = "trash"


@dataclass(frozen=True, slots=True)
class RecoveryCopy:
    copy_path: RelativePath
    """Path on the drive, from its root."""
    sha256: str
    size_bytes: int
    at: datetime
    """When this content was backed up (for the trash: when it was put there)."""
    kind: CopyKind
    modified_time_ns: int | None = None
    """Two-way current files only: the drive file's time at the last synchronisation.
    A different time means the file was edited on the drive since, not damaged."""


@dataclass(frozen=True, slots=True)
class RecoveryFile:
    path: RelativePath
    """Logical path inside the backup (the source's relative path)."""
    present: bool
    """Still followed by its backup (a versioned backup keeps following files deleted
    from the source); ``False`` once a mirror sent it to its trash."""
    copies: tuple[RecoveryCopy, ...]
    """Oldest first."""


@dataclass(frozen=True, slots=True)
class RecoverySet:
    name: str
    policy: SetPolicy
    source_root: str
    destination_root: RelativePath
    files: tuple[RecoveryFile, ...]
