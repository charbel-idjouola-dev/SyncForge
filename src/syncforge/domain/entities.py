"""Core domain entities: immutable snapshots of what SyncForge knows.

A file, one of its versions and a physical copy of that version are three
different things (D04). Nothing is persisted yet: the SQLite catalog comes later.
"""

from dataclasses import dataclass

from syncforge.domain.enums import FileKind, VolumeState
from syncforge.domain.errors import InvalidEntityStateError
from syncforge.domain.identifiers import FileId, FileVersionId, StoredCopyId, VolumeId
from syncforge.domain.paths import RelativePath


@dataclass(frozen=True, slots=True)
class Volume:
    """A storage volume (internal disk, external drive, USB key)."""

    id: VolumeId
    label: str
    state: VolumeState


@dataclass(frozen=True, slots=True)
class FileIdentity:
    """A logical file, followed across its versions, moves and renames."""

    id: FileId


@dataclass(frozen=True, slots=True)
class FileVersion:
    """One content state of a file."""

    id: FileVersionId
    file_id: FileId
    size_bytes: int
    modified_time_ns: int | None

    def __post_init__(self) -> None:
        if self.size_bytes < 0:
            raise InvalidEntityStateError("A file version cannot have a negative size.")


@dataclass(frozen=True, slots=True)
class StoredCopy:
    """A physical copy of a file version, at a path on a volume."""

    id: StoredCopyId
    version_id: FileVersionId
    volume_id: VolumeId
    path: RelativePath


@dataclass(frozen=True, slots=True)
class FileEntry:
    """What a volume reports about one file or directory."""

    path: RelativePath
    kind: FileKind
    size_bytes: int
    modified_time_ns: int | None

    def __post_init__(self) -> None:
        if self.size_bytes < 0:
            raise InvalidEntityStateError("An entry cannot have a negative size.")
        if self.kind is FileKind.DIRECTORY and self.size_bytes != 0:
            raise InvalidEntityStateError("A directory entry has a logical size of 0.")
