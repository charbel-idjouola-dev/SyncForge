"""Retention rules, clean-up plans and space levels (D03.2, D03-a/b/c, D03.7)."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from syncforge.domain.enums import RetentionVerdict, SpaceLevel
from syncforge.domain.identifiers import FileId, FileVersionId, StoredCopyId
from syncforge.domain.paths import make_relative_path
from syncforge.domain.retention import (
    RetentionPolicy,
    StoredVersion,
    judge,
    plan_cleanup,
    space_level,
)

R = RetentionVerdict
NOW = datetime(2027, 6, 30, 12, 0, tzinfo=UTC)  # a Wednesday
FILE = FileId(uuid4())


def copy(
    age: timedelta,
    *,
    name: str = "v",
    size: int = 10,
    current: bool = False,
    protected: bool = False,
    file_id: FileId = FILE,
) -> StoredVersion:
    return StoredVersion(
        StoredCopyId(uuid4()),
        file_id,
        FileVersionId(uuid4()),
        make_relative_path(f"SyncForge Versions/{name}"),
        size,
        "0" * 64,
        NOW - age,
        current,
        protected,
    )


def verdicts(*copies: StoredVersion) -> dict[str, RetentionVerdict]:
    return {str(j.copy.path.name): j.verdict for j in judge(copies, now=NOW)}


def d(days: float, hours: float = 0) -> timedelta:
    return timedelta(days=days, hours=hours)


def test_current_and_protected_are_always_kept() -> None:
    assert verdicts(
        copy(d(900), name="current", current=True),
        copy(d(900), name="protected", protected=True),
        copy(d(900), name="old"),
    ) == {"current": R.CURRENT, "protected": R.PROTECTED, "old": R.PRUNABLE}


def test_everything_younger_than_7_days_is_kept() -> None:
    assert verdicts(copy(d(0, 3), name="a"), copy(d(0, 2), name="b"), copy(d(7), name="c")) == {
        "a": R.RECENT,
        "b": R.RECENT,
        "c": R.RECENT,
    }


def test_between_7_and_30_days_the_last_of_each_day_is_kept() -> None:
    # 10 days ago: 3 versions the same day (09:00, 10:00, 11:00 UTC)
    assert verdicts(
        copy(d(10, 3), name="morning"),
        copy(d(10, 2), name="noon"),
        copy(d(10, 1), name="last of day"),
        copy(d(12), name="other day"),
    ) == {
        "morning": R.PRUNABLE,
        "noon": R.PRUNABLE,
        "last of day": R.DAILY,
        "other day": R.DAILY,
    }


def test_the_current_version_counts_as_last_of_its_day() -> None:
    assert verdicts(copy(d(10, 2), name="old"), copy(d(10, 1), name="now", current=True)) == {
        "old": R.PRUNABLE,
        "now": R.CURRENT,
    }


def test_between_30_days_and_12_months_the_last_of_each_week_is_kept() -> None:
    # NOW is Wednesday 2027-06-30; 63 and 61 days ago are Wed 28 and Fri 30 April (same ISO week)
    assert verdicts(
        copy(d(63), name="wednesday"), copy(d(61), name="friday"), copy(d(70), name="week before")
    ) == {"wednesday": R.PRUNABLE, "friday": R.WEEKLY, "week before": R.WEEKLY}


def test_older_than_12_months_is_prunable() -> None:
    assert verdicts(copy(d(366), name="old")) == {"old": R.PRUNABLE}


def test_files_are_judged_separately() -> None:
    other = FileId(uuid4())
    assert verdicts(copy(d(10, 2), name="mine"), copy(d(10, 1), name="theirs", file_id=other)) == {
        "mine": R.DAILY,
        "theirs": R.DAILY,
    }


def test_policy_periods_must_grow() -> None:
    with pytest.raises(ValueError):
        RetentionPolicy(keep_all=d(40))


def test_plan_takes_oldest_first_and_stops_at_the_target() -> None:
    copies = [
        copy(d(400), name="b", size=30),
        copy(d(500), name="a", size=50),
        copy(d(380), name="c", size=20),
        copy(d(1), name="recent", size=1000),
    ]
    everything = plan_cleanup(copies, now=NOW)
    assert [c.path.name for c in everything.copies] == ["a", "b", "c"]
    assert everything.freed_bytes == everything.prunable_bytes == 100
    assert everything.enough
    partial = plan_cleanup(copies, now=NOW, target_bytes=60)
    assert [c.path.name for c in partial.copies] == ["a", "b"]
    assert partial.enough
    impossible = plan_cleanup(copies, now=NOW, target_bytes=500)
    assert impossible.freed_bytes == 100
    assert not impossible.enough


@pytest.mark.parametrize(
    ("used", "level"),
    [
        (69, SpaceLevel.NORMAL),
        (70, SpaceLevel.INFORMATION),
        (85, SpaceLevel.WARNING),
        (95, SpaceLevel.CRITICAL),
        (100, SpaceLevel.CRITICAL),
    ],
)
def test_space_levels(used: int, level: SpaceLevel) -> None:
    assert space_level(used, 100) is level
    assert space_level(0, 0) is SpaceLevel.CRITICAL
