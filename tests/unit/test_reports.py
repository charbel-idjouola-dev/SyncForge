"""The summary of a period, without catalog (milestone 09 p)."""

from datetime import UTC, datetime, timedelta

from syncforge.application.history import EventKind, HistoryEvent, Outcome, Period
from syncforge.application.reports import (
    every_text,
    policy_text,
    summarise,
    used_ratio,
)
from syncforge.domain.retention import RetentionPolicy

T0 = datetime(2026, 12, 16, 10, tzinfo=UTC)


def run(outcome: Outcome, **counts: int) -> HistoryEvent:
    return HistoryEvent(
        f"op:{outcome}", T0, EventKind.BACKUP, "Documents", outcome, tuple(counts.items()), 10
    )


def test_failed_runs_and_files_not_copied_are_counted() -> None:
    events = [
        run(Outcome.DONE, copied=2),
        run(Outcome.FAILED),
        run(Outcome.PROBLEMS, copied=1, error=2),
        run(Outcome.CANCELLED),
    ]
    report = summarise(Period.MONTH, None, T0, events, [], None, [])
    (folder,) = report.folders
    counted = (folder.runs, folder.copied, folder.failed_runs, folder.problems)
    assert counted == (4, 3, 2, 2)  # the stopped run is not a failure
    assert folder.bytes_copied == 40
    assert len(report.problems) == 2


def test_a_fill_ratio_is_never_wrong() -> None:
    assert used_ratio(50, 200) == 0.25
    assert used_ratio(None, 200) is None
    assert used_ratio(50, None) is None and used_ratio(50, 0) is None
    assert used_ratio(-10, 200) is None  # figures that do not agree
    assert used_ratio(300, 200) is None


def test_settings_are_written_neutrally() -> None:
    assert every_text(timedelta(hours=6)) == "6h" and every_text(None) == "none"
    policy = RetentionPolicy(timedelta(days=7), timedelta(days=30), timedelta.max)
    assert policy_text(policy) == "7d 30d forever"
