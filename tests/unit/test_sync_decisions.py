"""Two-way decisions from the base and both sides, never from dates (D02.4)."""

import pytest

from syncforge.domain.enums import SyncAction as A
from syncforge.domain.paths import make_relative_path
from syncforge.domain.sync import SideState, SyncBase, decide

P = make_relative_path("a.txt")
BASE = SyncBase(P, "base", 4, 1, 4, 1)


def side(sha: str, mtime: int = 1) -> SideState:
    return SideState(4, mtime, sha)


@pytest.mark.parametrize(
    ("base", "pc", "key", "action"),
    [
        (BASE, side("base"), side("base"), A.NONE),
        (BASE, side("base", 99), side("base", 5), A.NONE),  # dates alone change nothing
        (BASE, side("pc"), side("base"), A.TO_KEY),
        (BASE, side("base"), side("key"), A.TO_PC),
        (BASE, side("pc"), side("key"), A.CONFLICT),
        (BASE, side("same"), side("same"), A.CONVERGED),
        (BASE, None, side("base"), A.DELETE_ON_KEY),
        (BASE, side("base"), None, A.DELETE_ON_PC),
        (BASE, None, None, A.FORGET),
        (BASE, None, side("key"), A.TO_PC),  # a modification wins over a deletion
        (BASE, side("pc"), None, A.TO_KEY),
        (None, side("pc"), None, A.TO_KEY),
        (None, None, side("key"), A.TO_PC),
        (None, side("x"), side("x"), A.CONVERGED),
        (None, side("pc"), side("key"), A.CONFLICT),
    ],
)
def test_decide(
    base: SyncBase | None, pc: SideState | None, key: SideState | None, action: A
) -> None:
    assert decide(P, base, pc, key).action is action


def test_a_newer_date_never_wins_a_conflict() -> None:
    plan = decide(P, BASE, side("pc", mtime=10**18), side("key", mtime=1))
    assert plan.action is A.CONFLICT


def test_notes_only_for_a_modification_against_a_deletion() -> None:
    assert decide(P, None, side("pc"), None).note is None
    assert decide(P, None, None, side("key")).note is None
    assert decide(P, BASE, side("pc"), side("base")).note is None
    assert decide(P, BASE, side("pc"), None).note == (
        "deleted on the drive, modified on the computer: kept"
    )
    assert decide(P, BASE, None, side("key")).note == (
        "deleted on the computer, modified on the drive: kept"
    )
