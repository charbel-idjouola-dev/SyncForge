"""Logical paths are relative, use '/' and refuse anything unsafe."""

from pathlib import PurePosixPath

import pytest

from syncforge.domain.errors import InvalidLogicalPathError
from syncforge.domain.paths import ROOT, make_relative_path, parent_of


@pytest.mark.parametrize(
    "value",
    ["report.pdf", "Documents/report.pdf", "Photos/2026/image.jpg", "été/ñandú 東京.txt"],
)
def test_valid_paths_are_accepted(value: str) -> None:
    assert make_relative_path(value) == PurePosixPath(value)


def test_redundant_separators_are_normalized() -> None:
    assert make_relative_path("Documents//report.pdf") == PurePosixPath("Documents/report.pdf")


@pytest.mark.parametrize(
    "value",
    [
        "",
        ".",
        "/Users/someone/file.txt",
        "../secret.txt",
        "Documents/../../secret.txt",
        "Documents\\report.pdf",
        "bad\x00name.txt",
    ],
)
def test_unsafe_paths_are_refused(value: str) -> None:
    with pytest.raises(InvalidLogicalPathError):
        make_relative_path(value)


def test_parent_of_top_level_entry_is_root() -> None:
    assert parent_of(make_relative_path("report.pdf")) == ROOT
    assert parent_of(make_relative_path("a/b/c.txt")) == make_relative_path("a/b")
