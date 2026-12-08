"""Real-file behaviour of LocalVolumeAdapter beyond the shared contract."""

import errno
import os
import sys
from pathlib import Path

import pytest

from syncforge.application.errors import (
    EntryNotFoundError,
    InsufficientSpaceError,
    InvalidOperationError,
    PermissionDeniedError,
    ReadOnlyVolumeError,
    StorageIOError,
    SyncForgeError,
    VolumeUnavailableError,
)
from syncforge.domain.enums import VolumeState
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.paths import ROOT, make_relative_path
from syncforge.infrastructure.platform.common.local_volume import (
    TEMPORARY_SUFFIX,
    LocalVolumeAdapter,
    translate_os_error,
)

pytestmark = pytest.mark.integration


class Interrupted(Exception):
    pass


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "volume"
    folder.mkdir()
    return folder


@pytest.fixture
def volume(root: Path) -> LocalVolumeAdapter:
    return LocalVolumeAdapter(root, new_volume_id(), label="Test")


def test_interrupted_write_keeps_previous_content_and_leaves_no_temporary(
    volume: LocalVolumeAdapter, root: Path
) -> None:
    (root / "data.txt").write_bytes(b"previous")
    with pytest.raises(Interrupted), volume.open_write(make_relative_path("data.txt")) as stream:
        stream.write(b"half")
        raise Interrupted
    assert (root / "data.txt").read_bytes() == b"previous"
    assert [p.name for p in root.iterdir()] == ["data.txt"]


def test_successful_write_leaves_no_temporary(volume: LocalVolumeAdapter, root: Path) -> None:
    with volume.open_write(make_relative_path("data.txt")) as stream:
        stream.write(b"content")
    assert (root / "data.txt").read_bytes() == b"content"
    assert not any(p.name.endswith(TEMPORARY_SUFFIX) for p in root.iterdir())


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need special rights on Windows")
def test_links_are_never_listed_nor_followed(volume: LocalVolumeAdapter, root: Path) -> None:
    (root / "real.txt").write_bytes(b"x")
    (root / "link.txt").symlink_to(root / "real.txt")
    assert [str(e.path) for e in volume.list_directory(ROOT)] == ["real.txt"]
    with pytest.raises(InvalidOperationError):
        volume.stat(make_relative_path("link.txt"))


def test_unplugged_volume(tmp_path: Path) -> None:
    volume = LocalVolumeAdapter(tmp_path / "absent", new_volume_id(), label="USB")
    assert not volume.is_available()
    assert volume.volume.state is VolumeState.OFFLINE
    with pytest.raises(VolumeUnavailableError):
        volume.list_directory(ROOT)
    with pytest.raises(VolumeUnavailableError):
        _ = volume.free_bytes


def test_volume_description(volume: LocalVolumeAdapter, root: Path) -> None:
    assert volume.root == root
    assert volume.volume.state is VolumeState.ONLINE
    assert volume.free_bytes > 0


def test_modification_time_is_reported(volume: LocalVolumeAdapter, root: Path) -> None:
    (root / "a.txt").write_bytes(b"abc")
    entry = volume.stat(make_relative_path("a.txt"))
    assert entry.modified_time_ns == (root / "a.txt").stat().st_mtime_ns


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (FileNotFoundError(errno.ENOENT, "x"), EntryNotFoundError),
        (NotADirectoryError(errno.ENOTDIR, "x"), InvalidOperationError),
        (IsADirectoryError(errno.EISDIR, "x"), InvalidOperationError),
        (PermissionError(errno.EACCES, "x"), PermissionDeniedError),
        (OSError(errno.ENOSPC, "x"), InsufficientSpaceError),
        (OSError(errno.EROFS, "x"), ReadOnlyVolumeError),
        (OSError(errno.EINVAL, "x"), InvalidOperationError),
        (OSError(errno.EIO, "x"), StorageIOError),
    ],
)
def test_os_errors_are_translated_with_their_cause(
    error: OSError, expected: type[SyncForgeError]
) -> None:
    with pytest.raises(expected) as caught:
        translate_os_error(error, "file.txt")
    assert caught.value.__cause__ is error


def test_write_failure_is_translated_and_cleaned(
    volume: LocalVolumeAdapter, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full_disk(_: int) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(os, "fsync", full_disk)
    with (
        pytest.raises(InsufficientSpaceError),
        volume.open_write(make_relative_path("big.bin")) as stream,
    ):
        stream.write(b"x" * 10)
    assert list(root.iterdir()) == []
