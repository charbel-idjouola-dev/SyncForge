"""The home screen's summary (D09.2): what is protected and what needs the owner."""

from datetime import UTC, datetime, timedelta

import pytest

from syncforge.application.overview import (
    AttentionKind,
    DriveFacts,
    FolderFacts,
    Protection,
    ScheduleFacts,
    next_run,
    summarise,
)
from syncforge.domain.enums import SetPolicy, SpaceLevel

pytestmark = pytest.mark.unit
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
GB = 10**9


def folder(name: str = "Docs", **changes: object) -> FolderFacts:
    values: dict[str, object] = {
        "name": name,
        "policy": SetPolicy.VERSIONED,
        "source": "C:\\Docs",
        "drive_label": "KEY",
        "last_done_at": NOW - timedelta(hours=1),
        "last_result": "completed",
    }
    values.update(changes)
    return FolderFacts(**values)  # type: ignore[arg-type]


def drive(**changes: object) -> DriveFacts:
    values: dict[str, object] = {
        "label": "KEY",
        "mount_point": "D:\\",
        "recognised": True,
        "capacity_bytes": 4 * GB,
        "free_bytes": 3 * GB,
        "last_verified_at": None,
        "damaged_copies": 0,
    }
    values.update(changes)
    return DriveFacts(**values)  # type: ignore[arg-type]


def test_nothing_followed_yet() -> None:
    overview = summarise((), (drive(),), (), NOW)
    assert overview.protection is Protection.NOTHING
    assert overview.next_automatic_run is None


def test_everything_copied_and_nothing_waiting_is_protected() -> None:
    overview = summarise((folder(),), (drive(),), (), NOW)
    assert overview.protection is Protection.PROTECTED
    assert overview.attention == ()
    assert overview.drives[0].space is SpaceLevel.NORMAL
    assert overview.drives[0].used_ratio == pytest.approx(0.25)


@pytest.mark.parametrize(
    ("facts", "kind"),
    [
        (folder(policy=SetPolicy.TWO_WAY, open_conflicts=2), AttentionKind.CONFLICT),
        (folder(last_done_at=None, last_result=None), AttentionKind.NEVER_DONE),
        (folder(last_result="partial"), AttentionKind.LAST_RUN_FAILED),
        (folder(last_result="problems"), AttentionKind.LAST_RUN_FAILED),
    ],
)
def test_folder_problems_need_attention(facts: FolderFacts, kind: AttentionKind) -> None:
    overview = summarise((facts,), (), (), NOW)
    assert overview.protection is Protection.ATTENTION
    assert [item.kind for item in overview.attention] == [kind]


def test_conflicts_are_counted() -> None:
    overview = summarise((folder(open_conflicts=3),), (), (), NOW)
    assert overview.attention[0].count == 3


def test_damaged_copies_and_space_need_attention() -> None:
    overview = summarise(
        (folder(),),
        (drive(damaged_copies=2, free_bytes=GB // 10),),
        (),
        NOW,
    )
    kinds = [item.kind for item in overview.attention]
    assert kinds == [AttentionKind.DAMAGED_COPIES, AttentionKind.SPACE]
    assert overview.drives[0].space is SpaceLevel.CRITICAL


def test_a_drive_that_is_away_has_no_space_level() -> None:
    overview = summarise((folder(),), (drive(mount_point=None, free_bytes=None),), (), NOW)
    assert overview.drives[0].space is None
    assert overview.drives[0].used_ratio is None
    assert overview.protection is Protection.PROTECTED


def test_information_level_is_not_an_alert() -> None:
    overview = summarise((folder(),), (drive(free_bytes=GB),), (), NOW)
    assert overview.drives[0].space is SpaceLevel.INFORMATION
    assert overview.protection is Protection.PROTECTED


def test_next_run_is_the_earliest_task() -> None:
    tasks = (
        ScheduleFacts(NOW - timedelta(hours=5), timedelta(hours=6)),
        ScheduleFacts(NOW - timedelta(days=1), timedelta(days=7)),
    )
    assert next_run(tasks, NOW) == NOW + timedelta(hours=1)


def test_a_task_never_run_or_late_is_due_now() -> None:
    assert next_run((ScheduleFacts(None, timedelta(days=1)),), NOW) == NOW
    late = ScheduleFacts(NOW - timedelta(days=3), timedelta(days=1))
    assert next_run((late,), NOW) == NOW


def test_a_folder_no_longer_followed_asks_for_nothing() -> None:
    """09 g: never copied, failing or in conflict, a stopped folder raises no alert."""
    stopped = FolderFacts(
        "Ancien",
        SetPolicy.TWO_WAY,
        "C:\\Ancien",
        "KEY",
        None,
        "failed",
        open_conflicts=2,
        stopped_at=NOW - timedelta(days=1),
    )
    followed = FolderFacts("Docs", SetPolicy.VERSIONED, "C:\\Docs", "KEY", NOW, "completed")
    alone = summarise((stopped,), (), (), NOW)
    assert alone.attention == () and alone.protection is Protection.NOTHING
    both = summarise((stopped, followed), (), (), NOW)
    assert both.attention == () and both.protection is Protection.PROTECTED
