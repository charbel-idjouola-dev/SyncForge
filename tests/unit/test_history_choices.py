import json
from datetime import UTC, datetime, timedelta

from syncforge.application.history import (
    DetailLine,
    Details,
    EventKind,
    HistoryEvent,
    Outcome,
    Period,
    QuietRuns,
    clusters,
    group_quiet,
    select,
    start_of,
    subjects,
    technical_report,
)

NOW = datetime(2026, 12, 9, 12, tzinfo=UTC)


def event(
    hours: int,
    *,
    kind: EventKind = EventKind.BACKUP,
    subject: str = "Documents",
    outcome: Outcome = Outcome.DONE,
    counts: tuple[tuple[str, int], ...] = (("copied", 1),),
) -> HistoryEvent:
    return HistoryEvent(
        ref=f"op:{hours}",
        at=NOW - timedelta(hours=hours),
        kind=kind,
        subject=subject,
        outcome=outcome,
        counts=counts,
    )


QUIET = (("unchanged", 12),)


def test_periods() -> None:
    assert start_of(Period.MONTH, NOW) == NOW - timedelta(days=30)
    assert start_of(Period.WEEK, NOW) == NOW - timedelta(days=7)
    assert start_of(Period.ALL, NOW) is None


def test_quiet_means_done_and_nothing_changed() -> None:
    assert event(1, counts=QUIET).quiet
    assert event(1, counts=()).quiet
    assert not event(1).quiet
    assert not event(1, counts=QUIET, outcome=Outcome.FAILED).quiet
    assert not event(1, kind=EventKind.RESTORE, counts=(("identical", 2),)).quiet
    assert not event(1, kind=EventKind.CHECK, counts=(("verified", 3),)).quiet


def test_problems() -> None:
    assert event(1, outcome=Outcome.PROBLEMS).has_problems
    assert event(1, outcome=Outcome.RUNNING).has_problems
    assert event(1, counts=(("copied", 3), ("error", 1))).has_problems
    assert event(1, kind=EventKind.CHECK, counts=(("damaged", 1),)).has_problems
    assert not event(1, kind=EventKind.CHECK, counts=(("verified", 3), ("damaged", 0))).has_problems
    assert not event(1, outcome=Outcome.CANCELLED).has_problems


def test_filters_keep_the_most_recent_first() -> None:
    old, new = event(800), event(1)
    mirror = event(2, kind=EventKind.MIRROR, subject="Photos")
    failed = event(3, outcome=Outcome.FAILED)
    every = [old, mirror, new, failed]
    assert select(every) == [new, mirror, failed, old]
    assert select(every, since=start_of(Period.MONTH, NOW)) == [new, mirror, failed]
    assert select(every, kind=EventKind.MIRROR) == [mirror]
    assert select(every, subject="Documents") == [new, failed, old]
    assert select(every, problems_only=True) == [failed]
    assert subjects(every) == ["Documents", "Photos"]


def test_runs_in_a_row_that_changed_nothing_become_one_line() -> None:
    a, b, c = (event(h, counts=QUIET) for h in (1, 2, 3))
    busy = event(4)
    d = event(5, counts=QUIET)
    e, f = event(6, counts=QUIET), event(7, counts=QUIET, subject="Photos")
    lines = group_quiet([a, b, c, busy, d, e, f])
    assert lines[0] == QuietRuns((a, b, c))
    assert lines[1] is busy
    group = lines[2]
    assert isinstance(group, QuietRuns) and group.events == (d, e, f)
    assert group.first == f.at and group.last == d.at
    assert group.subjects == ["Documents", "Photos"]


def test_a_single_quiet_run_stays_a_normal_line() -> None:
    quiet, busy = event(1, counts=QUIET), event(2)
    assert group_quiet([quiet, busy]) == [quiet, busy]


def test_clusters() -> None:
    t = [NOW, NOW + timedelta(minutes=3), NOW + timedelta(minutes=9), NOW + timedelta(hours=2)]
    assert clusters(t, timedelta(minutes=10)) == [[0, 1, 2], [3]]
    assert clusters([], timedelta(minutes=10)) == []


def test_technical_report_is_json_with_the_details_asked_for() -> None:
    first, second = event(1), event(2, outcome=Outcome.PROBLEMS)
    details = {first.ref: Details((DetailLine("a.txt", "copied"),), 1)}
    document = json.loads(technical_report([first, second], details, made_at=NOW))
    assert document["made_at"] == NOW.isoformat()
    assert document["events"][0]["files"] == [
        {"path": "a.txt", "what": "copied", "done": True, "note": None}
    ]
    assert document["events"][1]["outcome"] == "problems"
    assert "files" not in document["events"][1]


def test_a_copy_kept_for_a_file_deleted_long_ago_is_not_a_change() -> None:
    """Lab of 09 e: a file deleted from the computer is "kept" at every backup."""
    quiet = event(1, counts=(("kept", 1), ("unchanged", 5)))
    assert quiet.quiet
    lines = group_quiet([quiet, event(2, counts=(("kept", 1), ("unchanged", 5)))])
    assert len(lines) == 1 and isinstance(lines[0], QuietRuns)


def test_the_run_that_notices_a_deletion_is_a_change() -> None:
    """Lab of 09 h: the first run that keeps a copy of a deleted file is shown."""
    before = event(4, counts=(("unchanged", 3),))
    other = event(3, subject="Photos", counts=(("unchanged", 2),))
    noticed = event(2, counts=(("kept", 1), ("unchanged", 2)))
    again = event(1, counts=(("kept", 1), ("unchanged", 2)))
    later = event(0, counts=(("kept", 1), ("unchanged", 2)))
    lines = group_quiet([later, again, noticed, other, before])
    assert lines[0] == QuietRuns((later, again))
    assert lines[1] is noticed
    assert lines[2] == QuietRuns((other, before))
