"""How well each file of the followed folders is protected (UI-10, 11, 12; D09.2, D09-g).

A file of the computer is judged by its copies, one per protection (backup, mirror,
two-way) of its folder:

* a copy is **current** when it holds the file as it is now (same size and time as
  when it was copied) and was not found damaged;
* **older** when the file changed on the computer since;
* **damaged** when a drive check found it damaged or missing.

Only different drives count (D09-g): a backup and a mirror on the same key are one
copy, lost together with the key. The interface only displays these judgements.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from syncforge.domain.enums import SetPolicy
from syncforge.domain.identifiers import VolumeId


class Level(StrEnum):
    SEVERAL = "several"
    """Current copies on at least two different drives."""
    SINGLE = "single"
    """A current copy on one drive only."""
    OLDER = "older"
    """Changed on the computer since its last copy: the copy is older."""
    NEVER = "never"
    """Never copied (a new file, or excluded from every protection that copies)."""
    DAMAGED = "damaged"
    """Its only copies were found damaged or missing by a drive check."""


LEVELS_IN_ORDER = (Level.NEVER, Level.DAMAGED, Level.OLDER, Level.SINGLE, Level.SEVERAL)
"""From the most at risk to the best protected."""


class CopyState(StrEnum):
    CURRENT = "current"
    OLDER = "older"
    DAMAGED = "damaged"


@dataclass(frozen=True, slots=True)
class CopyFact:
    protection: str
    policy: SetPolicy
    volume_id: VolumeId
    drive_label: str
    state: CopyState
    copied_at: datetime | None
    path_on_drive: str | None


@dataclass(frozen=True, slots=True)
class FileProtection:
    path: str
    """Inside the followed folder."""
    size_bytes: int
    modified_at: datetime | None
    level: Level
    copies: tuple[CopyFact, ...]

    @property
    def drives(self) -> int:
        """Different drives holding a current copy."""
        return len({c.volume_id for c in self.copies if c.state is CopyState.CURRENT})


def judge(copies: Iterable[CopyFact]) -> Level:
    facts = list(copies)
    current = {c.volume_id for c in facts if c.state is CopyState.CURRENT}
    if len(current) >= 2:
        return Level.SEVERAL
    if current:
        return Level.SINGLE
    if any(c.state is CopyState.OLDER for c in facts):
        return Level.OLDER
    if any(c.state is CopyState.DAMAGED for c in facts):
        return Level.DAMAGED
    return Level.NEVER


@dataclass(frozen=True, slots=True)
class ProtectionOfFolder:
    name: str
    policy: SetPolicy
    drive_label: str
    stopped: bool


@dataclass(frozen=True, slots=True)
class FolderProtection:
    source: str
    """The folder of the computer."""
    protections: tuple[ProtectionOfFolder, ...]
    files: tuple[FileProtection, ...]
    """Most at risk first, then by path."""
    excluded: int
    """Files no protection of the folder copies (exclusion rules)."""
    missing: bool = False
    """The folder is no longer on the computer."""

    def count(self, level: Level) -> int:
        return sum(1 for f in self.files if f.level is level)

    @property
    def worst(self) -> Level | None:
        return next((level for level in LEVELS_IN_ORDER if self.count(level)), None)


def ordered(files: Iterable[FileProtection]) -> tuple[FileProtection, ...]:
    rank = {level: i for i, level in enumerate(LEVELS_IN_ORDER)}
    return tuple(sorted(files, key=lambda f: (rank[f.level], f.path.casefold())))
