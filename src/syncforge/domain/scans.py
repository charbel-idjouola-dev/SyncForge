"""What scans record about files (D04).

An observation is what one scan saw at one path. It is not a backup: stored
copies are a separate notion. A missing file is only ever reported, never
treated as a deletion.
"""

from dataclasses import dataclass

from syncforge.domain.enums import HashSource, ScanVerdict
from syncforge.domain.errors import InvalidEntityStateError
from syncforge.domain.identifiers import FileId, FileVersionId
from syncforge.domain.paths import RelativePath


def is_sha256(value: str) -> bool:
    return len(value) == 64 and all(c in "0123456789abcdef" for c in value)


@dataclass(frozen=True, slots=True)
class FileObservation:
    path: RelativePath
    verdict: ScanVerdict
    size_bytes: int | None = None
    modified_time_ns: int | None = None
    sha256: str | None = None
    hash_source: HashSource | None = None
    file_id: FileId | None = None
    version_id: FileVersionId | None = None
    moved_from: RelativePath | None = None
    note: str | None = None

    def __post_init__(self) -> None:
        if self.size_bytes is not None and self.size_bytes < 0:
            raise InvalidEntityStateError("A size cannot be negative.")
        if self.sha256 is not None and not is_sha256(self.sha256):
            raise InvalidEntityStateError("A SHA-256 must be 64 lowercase hexadecimal digits.")
        if (self.sha256 is None) != (self.hash_source is None):
            raise InvalidEntityStateError("A hash and its source go together.")
        if (self.verdict is ScanVerdict.MOVED) != (self.moved_from is not None):
            raise InvalidEntityStateError("Only a moved file has an origin path.")

    @property
    def is_present(self) -> bool:
        return self.verdict is not ScanVerdict.MISSING


@dataclass(frozen=True, slots=True)
class NewVersion:
    """A content state to add to the catalog (with its file if new)."""

    version_id: FileVersionId
    file_id: FileId
    size_bytes: int
    modified_time_ns: int | None
    sha256: str
    new_file: bool
