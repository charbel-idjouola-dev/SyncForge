"""What can be restored from a backup, and what a choice in the Restaurer page means (D09.3).

Pure judgements: the files come from the catalog (``infrastructure.restoring``), the
page only shows them. A restore never needs the computer's files to be present, and
never decides alone where to write: the default is a new folder beside the original.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import PurePosixPath

from syncforge.domain.enums import SetPolicy
from syncforge.domain.paths import RelativePath
from syncforge.domain.recovery import CopyKind, RecoveryCopy
from syncforge.domain.restores import RestoreRequest


@dataclass(frozen=True, slots=True)
class RestorableFile:
    path: RelativePath
    """Path inside the backup, as in the original folder."""
    on_computer: bool
    """Still in the original folder now."""
    copies: tuple[RecoveryCopy, ...]
    """Usable copies on the drive, oldest first; empty when none is left."""

    @property
    def deleted(self) -> bool:
        return not self.on_computer

    @property
    def latest(self) -> RecoveryCopy | None:
        """What a plain restore brings back: the current copy, else the newest one."""
        current = [c for c in self.copies if c.kind is CopyKind.CURRENT]
        if current:
            return current[-1]
        return self.copies[-1] if self.copies else None

    @property
    def name(self) -> str:
        return PurePosixPath(self.path).name


@dataclass(frozen=True, slots=True)
class BackupChoice:
    name: str
    policy: SetPolicy
    source_root: str
    drive_label: str
    drive_connected: bool
    """Connected and recognised with certainty: its copies can be read."""


def matches(file: RestorableFile, query: str, *, deleted_only: bool = False) -> bool:
    """Name search (any part of the path, case and accents as typed)."""
    if deleted_only and not file.deleted:
        return False
    wanted = query.strip().casefold()
    return not wanted or wanted in str(file.path).casefold()


def under(path: RelativePath, folder: RelativePath) -> bool:
    return path == folder or folder in PurePosixPath(path).parents


def requests_for(
    files: Iterable[RestorableFile], chosen: Iterable[RelativePath]
) -> list[RestoreRequest]:
    """Latest usable copy of each chosen file. Files without any copy are left out."""
    wanted = set(chosen)
    requests: list[RestoreRequest] = []
    for file in files:
        copy = file.latest
        if file.path in wanted and copy is not None:
            requests.append(_request(file.path, copy))
    return requests


def request_for_version(file: RestorableFile, copy: RecoveryCopy) -> RestoreRequest:
    if copy not in file.copies:
        raise ValueError("This copy is not one of the file's versions.")
    return _request(file.path, copy)


def _request(path: RelativePath, copy: RecoveryCopy) -> RestoreRequest:
    return RestoreRequest(path, copy.copy_path, copy.sha256, copy.size_bytes)


def without_copy(files: Iterable[RestorableFile], chosen: Iterable[RelativePath]) -> list[str]:
    """Chosen files that cannot be restored: no usable copy is left on the drive."""
    wanted = set(chosen)
    return sorted(str(f.path) for f in files if f.path in wanted and f.latest is None)


def new_folder_name(original: str, day: date, taken: Callable[[str], bool]) -> str:
    """``Documents (restauré le 2026-12-09)``, numbered if that name is taken."""
    base = f"{original} (restauré le {day:%Y-%m-%d})"
    name, number = base, 1
    while taken(name):
        number += 1
        name = f"{base[:-1]} {number})"
    return name


def versions_newest_first(file: RestorableFile) -> Sequence[RecoveryCopy]:
    return tuple(reversed(file.copies))


# ----- Restore points (milestone 09 o, D08.9, D09-i) -------------------------------------


@dataclass(frozen=True, slots=True)
class RestorePoint:
    """One pass of a backup or mirror that went well: the state of the folder then."""

    id: str
    at: datetime
    """When the pass finished."""
    files: int
    """Files of the folder at that moment."""


@dataclass(frozen=True, slots=True)
class PointContent:
    point: RestorePoint
    files: tuple[RestorableFile, ...]
    """Each file as it was at the point: its one copy is the version of that moment."""
    unavailable: tuple[str, ...]
    """Files of the point whose version is no longer on the drive (clean-up, damage)."""
    newer: int
    """Files of the folder now that were not there at the point: never touched (D08.3)."""

    @property
    def complete(self) -> bool:
        return not self.unavailable
