"""Logical paths, identical on every operating system.

A ``RelativePath`` is always relative to the root of a volume and always uses ``/``.
Converting it to a real Windows or macOS path is the job of a platform adapter.
"""

from pathlib import PurePosixPath
from typing import NewType

from syncforge.domain.errors import InvalidLogicalPathError

RelativePath = NewType("RelativePath", PurePosixPath)

ROOT = RelativePath(PurePosixPath("."))
"""The root directory of a volume. Only usable as a directory."""


def make_relative_path(value: str) -> RelativePath:
    """Validate ``value`` and return it as a logical path.

    Refused: empty paths, the root itself, absolute paths, ``..`` components,
    backslashes (a separator on Windows but a plain character on macOS) and
    null characters.
    """
    if "\x00" in value:
        raise InvalidLogicalPathError("Null characters are not allowed in a path.")
    if "\\" in value:
        raise InvalidLogicalPathError("Use '/' as separator; '\\' is not allowed.")
    path = PurePosixPath(value)
    if path.is_absolute():
        raise InvalidLogicalPathError(f"Absolute paths are not allowed: {value!r}.")
    if ".." in path.parts:
        raise InvalidLogicalPathError(f"Parent traversal '..' is not allowed: {value!r}.")
    if path == PurePosixPath("."):
        raise InvalidLogicalPathError("A path must name a file or directory, not the root.")
    return RelativePath(path)


def parent_of(path: RelativePath) -> RelativePath:
    """Return the parent directory (``ROOT`` for a top-level entry)."""
    return RelativePath(path.parent)
