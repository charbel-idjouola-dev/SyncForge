"""Behaviour required from every VolumeAdapter.

These tests only use the ``VolumeAdapter`` contract, never fake-specific setup,
so the same suite runs against the in-memory fake and the real local adapter
(temporary folder on the machine running the tests).
"""

from collections.abc import Callable
from pathlib import Path

import pytest

from syncforge.application.errors import (
    EntryAlreadyExistsError,
    EntryNotFoundError,
    InvalidOperationError,
)
from syncforge.application.ports.filesystem import VolumeAdapter
from syncforge.domain.enums import FileKind
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.paths import ROOT, RelativePath, make_relative_path
from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter
from syncforge.infrastructure.testing.fake_volume import FakeVolumeAdapter

VolumeFactory = Callable[[Path], VolumeAdapter]


def make_fake(_: Path) -> VolumeAdapter:
    return FakeVolumeAdapter(new_volume_id())


def make_local(tmp_path: Path) -> VolumeAdapter:
    root = tmp_path / "volume"
    root.mkdir()
    return LocalVolumeAdapter(root, new_volume_id(), label="Local test volume")


@pytest.fixture(params=[make_fake, make_local], ids=["fake", "local"])
def volume(request: pytest.FixtureRequest, tmp_path: Path) -> VolumeAdapter:
    factory: VolumeFactory = request.param
    return factory(tmp_path)


def p(value: str) -> RelativePath:
    return make_relative_path(value)


def write(volume: VolumeAdapter, path: RelativePath, data: bytes) -> None:
    with volume.open_write(path) as stream:
        stream.write(data)


def read(volume: VolumeAdapter, path: RelativePath) -> bytes:
    with volume.open_read(path) as stream:
        return stream.read()


def test_new_volume_is_empty_and_available(volume: VolumeAdapter) -> None:
    assert volume.is_available()
    assert volume.list_directory(ROOT) == ()
    assert volume.stat(ROOT).kind is FileKind.DIRECTORY


def test_write_then_read(volume: VolumeAdapter) -> None:
    write(volume, p("hello.txt"), b"Hello")
    assert read(volume, p("hello.txt")) == b"Hello"
    entry = volume.stat(p("hello.txt"))
    assert (entry.kind, entry.size_bytes) == (FileKind.FILE, 5)


def test_parents_are_never_created_implicitly(volume: VolumeAdapter) -> None:
    with pytest.raises(EntryNotFoundError):
        write(volume, p("Missing/file.txt"), b"x")
    with pytest.raises(EntryNotFoundError):
        volume.create_directory(p("A/B"))
    volume.create_directory(p("A"))
    volume.create_directory(p("A/B"))
    write(volume, p("A/B/file.txt"), b"x")
    assert [e.path for e in volume.list_directory(p("A"))] == [p("A/B")]


def test_directory_already_exists(volume: VolumeAdapter) -> None:
    volume.create_directory(p("A"))
    with pytest.raises(EntryAlreadyExistsError):
        volume.create_directory(p("A"))


def test_listing_is_sorted_and_direct_children_only(volume: VolumeAdapter) -> None:
    volume.create_directory(p("Docs"))
    volume.create_directory(p("Docs/Sub"))
    for name in ("b.txt", "a.txt", "Sub/deep.txt"):
        write(volume, p(f"Docs/{name}"), b"x")
    names = [str(e.path) for e in volume.list_directory(p("Docs"))]
    assert names == ["Docs/Sub", "Docs/a.txt", "Docs/b.txt"]


def test_parent_that_is_a_file_is_refused(volume: VolumeAdapter) -> None:
    write(volume, p("file.txt"), b"x")
    with pytest.raises(InvalidOperationError):
        write(volume, p("file.txt/child.txt"), b"x")


def test_replace_moves_and_overwrites(volume: VolumeAdapter) -> None:
    write(volume, p("new.tmp"), b"new")
    write(volume, p("current.txt"), b"old")
    volume.replace(p("new.tmp"), p("current.txt"))
    assert read(volume, p("current.txt")) == b"new"
    with pytest.raises(EntryNotFoundError):
        volume.stat(p("new.tmp"))


def test_replace_with_missing_source_keeps_destination(volume: VolumeAdapter) -> None:
    write(volume, p("current.txt"), b"old")
    with pytest.raises(EntryNotFoundError):
        volume.replace(p("missing.tmp"), p("current.txt"))
    assert read(volume, p("current.txt")) == b"old"


def test_remove_file(volume: VolumeAdapter) -> None:
    write(volume, p("x.txt"), b"x")
    volume.remove_file(p("x.txt"))
    with pytest.raises(EntryNotFoundError):
        volume.stat(p("x.txt"))
    with pytest.raises(EntryNotFoundError):
        volume.remove_file(p("x.txt"))


def test_remove_file_refuses_directories(volume: VolumeAdapter) -> None:
    volume.create_directory(p("Folder"))
    with pytest.raises(InvalidOperationError):
        volume.remove_file(p("Folder"))
    assert volume.stat(p("Folder")).kind is FileKind.DIRECTORY
