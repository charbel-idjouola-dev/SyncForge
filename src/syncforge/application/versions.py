"""The versions of one file and the comparison of two (UI-18, D09.4, D09-h).

Every version SyncForge keeps of a file of the computer: the backup and mirror
versions (one per change), and for a two-way pair the file on the drive and the old
copies kept in "SyncForge Versions". The interface only displays this.
"""

import difflib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from syncforge.domain.enums import SetPolicy
from syncforge.domain.identifiers import VolumeId

TEXT_AT_MOST = 2 * 1024 * 1024
"""A text is compared line by line up to 2 MB (D09-h); beyond, by its facts only."""
DIFF_LINES_AT_MOST = 2000
"""Lines of differences shown; the rest is counted."""


class VersionState(StrEnum):
    AVAILABLE = "available"
    SUSPECT = "suspect"
    """A drive check found it damaged."""
    MISSING = "missing"
    """A drive check did not find it."""


@dataclass(frozen=True, slots=True)
class VersionLine:
    key: str
    """Identifies the copy on its drive (a stored copy, a two-way file or kept copy)."""
    file: str
    """The file, inside its folder."""
    protection: str
    policy: SetPolicy
    volume_id: VolumeId
    drive_label: str
    path_on_drive: str
    size_bytes: int
    sha256: str
    saved_at: datetime
    current: bool
    """The copy of the file as it was last copied (the others are older versions)."""
    protected: bool
    can_protect: bool
    """Only backup and mirror versions can be protected (D03.5)."""
    state: VersionState
    last_verified_at: datetime | None = None
    in_trash: bool = False
    """Put in a mirror's trash, or kept by a two-way pair after a deletion."""

    @property
    def readable(self) -> bool:
        return self.state is VersionState.AVAILABLE


@dataclass(frozen=True, slots=True)
class FileHistory:
    source: str
    path: str
    versions: tuple[VersionLine, ...]
    """Most recent first."""


def newest_first(versions: Sequence[VersionLine]) -> tuple[VersionLine, ...]:
    return tuple(sorted(versions, key=lambda v: (v.saved_at, v.current), reverse=True))


class DiffKind(StrEnum):
    SAME = "same"
    """Same content (same fingerprint)."""
    TEXT = "text"
    FACTS = "facts"
    """Not a text, or too big: size, date and fingerprint only."""


@dataclass(frozen=True, slots=True)
class Comparison:
    older: VersionLine
    newer: VersionLine
    kind: DiffKind
    lines: tuple[str, ...] = ()
    """``+ `` added in the newer, ``- `` removed, ``@@`` where."""
    added: int = 0
    removed: int = 0
    more: int = 0
    """Lines of differences not shown."""


def as_text(data: bytes) -> str | None:
    """The text of a file, or ``None`` when it does not look like a text."""
    if b"\x00" in data[:8192]:
        return None
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return None


def order(a: VersionLine, b: VersionLine) -> tuple[VersionLine, VersionLine]:
    return (a, b) if (a.saved_at, a.current) <= (b.saved_at, b.current) else (b, a)


def compare(
    a: VersionLine, b: VersionLine, older_text: str | None, newer_text: str | None
) -> Comparison:
    """Texts are given in the order of ``order(a, b)``; ``None``: not a text."""
    older, newer = order(a, b)
    if older.sha256 == newer.sha256:
        return Comparison(older, newer, DiffKind.SAME)
    if older_text is None or newer_text is None:
        return Comparison(older, newer, DiffKind.FACTS)
    diff = [
        line.rstrip("\n")
        for line in difflib.unified_diff(
            older_text.splitlines(), newer_text.splitlines(), lineterm="", n=1
        )
    ][2:]  # without the two lines naming the files
    added = sum(1 for line in diff if line.startswith("+"))
    removed = sum(1 for line in diff if line.startswith("-"))
    shown = tuple(_readable(line) for line in diff[:DIFF_LINES_AT_MOST])
    return Comparison(
        older,
        newer,
        DiffKind.TEXT,
        shown,
        added,
        removed,
        max(0, len(diff) - DIFF_LINES_AT_MOST),
    )


def _readable(line: str) -> str:
    if line.startswith("@@"):
        return "…"
    return f"{line[0]} {line[1:]}" if line[:1] in "+- " else line
