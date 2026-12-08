"""Retention rules: which copies of older versions a backup volume keeps (D03, D03-a/b/c).

Pure functions, no I/O. Copies of one file are judged together:

* the current version of a file is always kept;
* a protected version is always kept (never deleted by a clean-up);
* up to ``keep_all`` old, every version is kept;
* up to ``daily`` old, the last version of each UTC day is kept;
* up to ``weekly`` old, the last version of each ISO week is kept;
* anything else is prunable.

"Last of its day / week" counts every version of the file, including the current
one: if the current version is from that day, the older ones of that day go.
"""

from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from syncforge.domain.enums import RetentionVerdict, SpaceLevel
from syncforge.domain.identifiers import FileId, FileVersionId, StoredCopyId
from syncforge.domain.paths import RelativePath

R = RetentionVerdict


@dataclass(frozen=True, slots=True)
class RetentionPolicy:
    keep_all: timedelta = timedelta(days=7)
    daily: timedelta = timedelta(days=30)
    weekly: timedelta = timedelta(days=365)

    def __post_init__(self) -> None:
        if not timedelta(0) <= self.keep_all <= self.daily <= self.weekly:
            raise ValueError("Retention periods must grow: keep_all <= daily <= weekly.")


DEFAULT_POLICY = RetentionPolicy()


@dataclass(frozen=True, slots=True)
class StoredVersion:
    """One copy of a version on a volume, as the retention rules see it."""

    copy_id: StoredCopyId
    file_id: FileId
    version_id: FileVersionId
    path: RelativePath
    size_bytes: int
    sha256: str
    backed_up_at: datetime
    current: bool
    protected: bool


@dataclass(frozen=True, slots=True)
class Judged:
    copy: StoredVersion
    verdict: RetentionVerdict

    @property
    def prunable(self) -> bool:
        return self.verdict is R.PRUNABLE


def _day(at: datetime) -> Hashable:
    return at.astimezone(UTC).date()


def _week(at: datetime) -> Hashable:
    year, week, _ = at.astimezone(UTC).isocalendar()
    return (year, week)


def _last_per(
    versions: list[StoredVersion], bucket: Callable[[datetime], Hashable]
) -> set[StoredCopyId]:
    latest: dict[Hashable, StoredVersion] = {}
    for version in versions:
        key = bucket(version.backed_up_at)
        if key not in latest or version.backed_up_at >= latest[key].backed_up_at:
            latest[key] = version
    return {version.copy_id for version in latest.values()}


def judge(
    copies: Iterable[StoredVersion], *, now: datetime, policy: RetentionPolicy = DEFAULT_POLICY
) -> list[Judged]:
    """Verdict for every copy, oldest first within each file."""
    by_file: defaultdict[FileId, list[StoredVersion]] = defaultdict(list)
    for copy in copies:
        by_file[copy.file_id].append(copy)
    result: list[Judged] = []
    for versions in by_file.values():
        versions.sort(key=lambda v: v.backed_up_at)
        last_of_day = _last_per(versions, _day)
        last_of_week = _last_per(versions, _week)
        for version in versions:
            age = now - version.backed_up_at
            if version.current:
                verdict = R.CURRENT
            elif version.protected:
                verdict = R.PROTECTED
            elif age <= policy.keep_all:
                verdict = R.RECENT
            elif age <= policy.daily and version.copy_id in last_of_day:
                verdict = R.DAILY
            elif age <= policy.weekly and version.copy_id in last_of_week:
                verdict = R.WEEKLY
            else:
                verdict = R.PRUNABLE
            result.append(Judged(version, verdict))
    return result


@dataclass(frozen=True, slots=True)
class CleanupPlan:
    """Prunable copies proposed for deletion, oldest first (D03-b)."""

    copies: tuple[StoredVersion, ...]
    prunable_bytes: int
    target_bytes: int | None

    @property
    def freed_bytes(self) -> int:
        return sum(copy.size_bytes for copy in self.copies)

    @property
    def enough(self) -> bool:
        return self.target_bytes is None or self.freed_bytes >= self.target_bytes


def plan_cleanup(
    copies: Iterable[StoredVersion],
    *,
    now: datetime,
    policy: RetentionPolicy = DEFAULT_POLICY,
    target_bytes: int | None = None,
) -> CleanupPlan:
    """Oldest prunable copies first; stops once ``target_bytes`` would be freed."""
    prunable = sorted(
        (judged.copy for judged in judge(copies, now=now, policy=policy) if judged.prunable),
        key=lambda copy: (copy.backed_up_at, str(copy.path)),
    )
    total = sum(copy.size_bytes for copy in prunable)
    if target_bytes is None:
        return CleanupPlan(tuple(prunable), total, None)
    chosen: list[StoredVersion] = []
    freed = 0
    for copy in prunable:
        if freed >= target_bytes:
            break
        chosen.append(copy)
        freed += copy.size_bytes
    return CleanupPlan(tuple(chosen), total, target_bytes)


def space_level(used_bytes: int, capacity_bytes: int) -> SpaceLevel:
    """Normal below 70 %, information from 70 %, warning from 85 %, critical from 95 %."""
    if capacity_bytes <= 0:
        return SpaceLevel.CRITICAL
    ratio = used_bytes / capacity_bytes
    if ratio >= 0.95:
        return SpaceLevel.CRITICAL
    if ratio >= 0.85:
        return SpaceLevel.WARNING
    if ratio >= 0.70:
        return SpaceLevel.INFORMATION
    return SpaceLevel.NORMAL
