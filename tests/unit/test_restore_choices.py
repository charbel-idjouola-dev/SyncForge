"""What a choice in the Restaurer page means (pure rules)."""

from datetime import UTC, date, datetime

import pytest

from syncforge.application.restore import (
    RestorableFile,
    matches,
    new_folder_name,
    request_for_version,
    requests_for,
    under,
    versions_newest_first,
    without_copy,
)
from syncforge.domain.paths import make_relative_path as p
from syncforge.domain.recovery import CopyKind, RecoveryCopy


def copy(path: str, day: int, kind: CopyKind, size: int = 10) -> RecoveryCopy:
    return RecoveryCopy(p(path), f"sha-{path}", size, datetime(2026, 12, day, tzinfo=UTC), kind)


OLD = copy("B/Versions/a.txt", 1, CopyKind.VERSION)
CURRENT = copy("B/a.txt", 2, CopyKind.CURRENT)
TRASHED = copy("B/Trash/b.txt", 5, CopyKind.TRASH)
A = RestorableFile(p("Docs/a.txt"), True, (OLD, CURRENT))
B = RestorableFile(p("b.txt"), False, (TRASHED,))
LOST = RestorableFile(p("lost.txt"), False, ())


def test_latest_is_the_current_copy_even_if_a_trash_copy_is_newer() -> None:
    newer_trash = copy("B/Trash/a.txt", 9, CopyKind.TRASH)
    file = RestorableFile(p("a.txt"), True, (OLD, CURRENT, newer_trash))
    assert file.latest is CURRENT
    assert B.latest is TRASHED
    assert LOST.latest is None


def test_deleted_means_no_longer_on_the_computer() -> None:
    assert B.deleted and not A.deleted


def test_search_by_any_part_of_the_path() -> None:
    assert matches(A, "DOCS") and matches(A, " a.t ") and matches(A, "")
    assert not matches(A, "b.txt")
    assert matches(B, "", deleted_only=True)
    assert not matches(A, "", deleted_only=True)


def test_under_a_folder() -> None:
    assert under(p("Docs/a.txt"), p("Docs"))
    assert under(p("Docs"), p("Docs"))
    assert not under(p("Docs2/a.txt"), p("Docs"))


def test_requests_use_the_latest_copy_and_skip_files_without_copy() -> None:
    requests = requests_for([A, B, LOST], [p("Docs/a.txt"), p("b.txt"), p("lost.txt")])
    assert [(str(r.target), str(r.copy_path)) for r in requests] == [
        ("Docs/a.txt", "B/a.txt"),
        ("b.txt", "B/Trash/b.txt"),
    ]
    assert without_copy([A, B, LOST], [p("lost.txt"), p("b.txt")]) == ["lost.txt"]


def test_an_older_version_goes_back_under_its_own_name() -> None:
    request = request_for_version(A, OLD)
    assert (str(request.target), str(request.copy_path)) == ("Docs/a.txt", "B/Versions/a.txt")
    with pytest.raises(ValueError):
        request_for_version(A, TRASHED)
    assert versions_newest_first(A) == (CURRENT, OLD)


def test_the_new_folder_is_numbered_when_taken() -> None:
    day = date(2026, 12, 9)
    assert new_folder_name("Docs", day, lambda _: False) == "Docs (restauré le 2026-12-09)"
    taken = {"Docs (restauré le 2026-12-09)", "Docs (restauré le 2026-12-09 2)"}
    assert new_folder_name("Docs", day, taken.__contains__) == "Docs (restauré le 2026-12-09 3)"
