"""Exclusion rules (milestone 09 i)."""

import pytest

from syncforge.application.exclusions import (
    SUGGESTIONS,
    InvalidRule,
    describe,
    is_excluded_by,
    normalise,
)
from syncforge.domain.paths import make_relative_path as p


@pytest.mark.parametrize(
    ("text", "stored"),
    [
        (" *.tmp ", "*.tmp"),
        ("Brouillons\\Anciens\\", "Brouillons/Anciens"),
        ("/Photos//Vacances/", "Photos/Vacances"),
    ],
)
def test_rules_are_stored_in_one_form(text: str, stored: str) -> None:
    assert normalise(text) == stored


@pytest.mark.parametrize(
    "text", ["", "   ", "*", "*/*", "../Autre", "a/../b", "C:/Users", "x" * 261, "/"]
)
def test_unsafe_or_empty_rules_are_refused(text: str) -> None:
    with pytest.raises(InvalidRule):
        normalise(text)


def test_a_name_or_pattern_matches_anywhere_ignoring_case() -> None:
    assert is_excluded_by(["*.tmp"], p("a/b/Rapport.TMP"))
    assert is_excluded_by(["node_modules"], p("site/node_modules/x/y.js"))
    assert is_excluded_by(["~$*"], p("~$Lettre.docx"))
    assert not is_excluded_by(["*.tmp"], p("a/tmp.txt"))
    assert not is_excluded_by(["node_modules"], p("site/node_modules2/x.js"))


def test_a_path_matches_only_from_the_top_of_the_folder() -> None:
    rule = ["Brouillons/Anciens"]
    assert is_excluded_by(rule, p("Brouillons/Anciens"))
    assert is_excluded_by(rule, p("brouillons/anciens/a/b.txt"))
    assert not is_excluded_by(rule, p("Brouillons/Anciens2/a.txt"))
    assert not is_excluded_by(rule, p("Autre/Brouillons/Anciens/a.txt"))
    assert not is_excluded_by(rule, p("Brouillons"))
    assert not is_excluded_by([], p("Brouillons/Anciens"))


def test_suggestions_are_valid_rules_and_rules_read_in_french() -> None:
    for patterns in SUGGESTIONS.values():
        assert all(normalise(rule) == rule for rule in patterns)
    assert "partout" in describe("*.tmp") and "partout" in describe("Thumbs.db")
    assert "tout ce qu'il contient" in describe("Brouillons/Anciens")
