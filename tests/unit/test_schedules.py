"""Automatic tasks: periods, due tasks and missed runs (D07.3, D07.4)."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from syncforge.domain.enums import ScheduleKind
from syncforge.domain.errors import InvalidEntityStateError
from syncforge.domain.identifiers import BackupSetId, VolumeId
from syncforge.domain.schedules import Schedule, format_period, parse_period

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("text", "period"),
    [("6h", timedelta(hours=6)), ("1d", timedelta(days=1)), (" 7D ", timedelta(days=7))],
)
def test_parse_period(text: str, period: timedelta) -> None:
    assert parse_period(text) == period


@pytest.mark.parametrize("text", ["", "0h", "30m", "1w", "h", "-1d"])
def test_bad_periods(text: str) -> None:
    with pytest.raises(InvalidEntityStateError):
        parse_period(text)


def test_format_period() -> None:
    assert format_period(timedelta(days=7)) == "7d"
    assert format_period(timedelta(hours=6)) == "6h"
    assert format_period(timedelta(hours=36)) == "36h"


def task(last: datetime | None, period: timedelta = timedelta(days=1)) -> Schedule:
    return Schedule(
        1, ScheduleKind.BACKUP, BackupSetId(uuid4()), VolumeId(uuid4()), period, last, None
    )


def test_due_and_missed() -> None:
    assert task(None).is_due(NOW)
    assert task(None).missed(NOW) == 0
    assert not task(NOW - timedelta(hours=23)).is_due(NOW)
    assert task(NOW - timedelta(days=1)).is_due(NOW)
    assert task(NOW - timedelta(days=1)).missed(NOW) == 0
    assert task(NOW - timedelta(days=4, hours=1)).missed(NOW) == 3


def test_kind_and_set_must_agree() -> None:
    with pytest.raises(InvalidEntityStateError):
        Schedule(
            1,
            ScheduleKind.VERIFY,
            BackupSetId(uuid4()),
            VolumeId(uuid4()),
            timedelta(days=7),
            None,
            None,
        )
    with pytest.raises(InvalidEntityStateError):
        Schedule(1, ScheduleKind.BACKUP, None, VolumeId(uuid4()), timedelta(days=1), None, None)
    with pytest.raises(InvalidEntityStateError):
        task(None, timedelta(minutes=30))
