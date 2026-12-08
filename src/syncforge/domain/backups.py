"""Backup sets and what a backup run records (D02.7, D06, D08-b)."""

from dataclasses import dataclass
from datetime import datetime

from syncforge.domain.enums import BackupItemStatus, SetPolicy
from syncforge.domain.errors import InvalidEntityStateError
from syncforge.domain.identifiers import BackupSetId, FileId, FileVersionId, VolumeId
from syncforge.domain.paths import RelativePath


@dataclass(frozen=True, slots=True)
class BackupSet:
    """One source folder backed up to one folder of a destination volume."""

    id: BackupSetId
    name: str
    source_root: str
    destination_volume_id: VolumeId
    destination_root: RelativePath
    created_at: datetime
    policy: SetPolicy = SetPolicy.VERSIONED

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise InvalidEntityStateError("A backup set needs a name.")
        if not self.source_root:
            raise InvalidEntityStateError("A backup set needs a source folder.")


@dataclass(frozen=True, slots=True)
class TrackedFile:
    """What the catalog knows about one source path of a backup set."""

    source_path: RelativePath
    file_id: FileId
    source_size_bytes: int
    source_modified_time_ns: int | None
    version_id: FileVersionId
    sha256: str
    version_created_at: datetime
    copy_path: RelativePath | None
    """Where the latest version's available copy is on the destination, if any."""


@dataclass(frozen=True, slots=True)
class BackupItem:
    path: RelativePath
    status: BackupItemStatus
    bytes_copied: int = 0
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class BackedUpFile:
    """Everything to record, in one transaction, after a file was installed."""

    source_path: RelativePath
    file_id: FileId
    new_file: bool
    version_id: FileVersionId
    new_version: bool
    sha256: str
    size_bytes: int
    source_modified_time_ns: int | None
    copy_path: RelativePath
    superseded_copy: tuple[RelativePath, RelativePath] | None
    """(old path, new path in the versions folder) of the copy moved aside."""
    bytes_copied: int


@dataclass(frozen=True, slots=True)
class MovedFile:
    """A tracked file found under another path of the source, with the same content."""

    file_id: FileId
    old_path: RelativePath
    new_path: RelativePath
    old_copy: RelativePath
    new_copy: RelativePath
    size_bytes: int
    modified_time_ns: int | None
