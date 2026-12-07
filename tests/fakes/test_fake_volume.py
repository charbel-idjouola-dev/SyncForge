"""The fake volume simulates drive failures and never leaves a partial change."""

import builtins
import io
import os

import pytest

from syncforge.application.errors import (
    EntryNotFoundError,
    InsufficientSpaceError,
    InvalidOperationError,
    ReadOnlyVolumeError,
    StorageIOError,
    VolumeUnavailableError,
)
from syncforge.domain.enums import VolumeState
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.paths import RelativePath, make_relative_path
from syncforge.infrastructure.testing.fake_volume import FakeVolumeAdapter

REPORT = make_relative_path("Documents/report.txt")


def read(volume: FakeVolumeAdapter, path: RelativePath) -> bytes:
    with volume.open_read(path) as stream:
        return stream.read()


def write(volume: FakeVolumeAdapter, path: RelativePath, data: bytes) -> None:
    with volume.open_write(path) as stream:
        stream.write(data)


@pytest.fixture
def volume() -> FakeVolumeAdapter:
    fake = FakeVolumeAdapter(new_volume_id(), capacity_bytes=100)
    fake.add_file(REPORT, b"original")
    return fake


@pytest.fixture(autouse=True)
def forbid_real_disk_access(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any attempt to touch the real file system makes the test fail."""

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("The fake volume must never access the real disk.")

    monkeypatch.setattr(builtins, "open", refuse)
    monkeypatch.setattr(io, "open", refuse)
    monkeypatch.setattr(os, "open", refuse)


def snapshot(volume: FakeVolumeAdapter) -> tuple[object, ...]:
    entries = volume.list_directory(make_relative_path("Documents"))
    return tuple((e, read(volume, e.path)) for e in entries), volume.used_bytes


# ----- Normal behaviour -------------------------------------------------------------


def test_space_accounting(volume: FakeVolumeAdapter) -> None:
    assert volume.used_bytes == len(b"original")
    assert volume.free_bytes == 100 - len(b"original")
    write(volume, make_relative_path("Documents/new.txt"), b"12345")
    assert volume.used_bytes == len(b"original") + 5


def test_overwrite_updates_content_and_time(volume: FakeVolumeAdapter) -> None:
    before = volume.stat(REPORT).modified_time_ns
    write(volume, REPORT, b"updated")
    assert read(volume, REPORT) == b"updated"
    after = volume.stat(REPORT).modified_time_ns
    assert before is not None and after is not None and after > before


def test_volume_state_reflects_failures(volume: FakeVolumeAdapter) -> None:
    assert volume.volume.state is VolumeState.ONLINE
    volume.set_read_only(True)
    assert volume.volume.state is VolumeState.READ_ONLY
    volume.set_available(False)
    assert volume.volume.state is VolumeState.OFFLINE


# ----- Failure scenarios ----------------------------------------------------------


def test_scenario_a_disconnected_drive(volume: FakeVolumeAdapter) -> None:
    volume.set_available(False)
    with pytest.raises(VolumeUnavailableError):
        read(volume, REPORT)
    with pytest.raises(VolumeUnavailableError):
        volume.stat(REPORT)
    volume.set_available(True)
    assert read(volume, REPORT) == b"original"


def test_scenario_a_bis_unplugged_during_write(volume: FakeVolumeAdapter) -> None:
    with pytest.raises(VolumeUnavailableError), volume.open_write(REPORT) as stream:
        stream.write(b"half written")
        volume.set_available(False)
    volume.set_available(True)
    assert read(volume, REPORT) == b"original"


def test_scenario_b_write_failure(volume: FakeVolumeAdapter) -> None:
    before = snapshot(volume)
    volume.fail_next_write()
    with pytest.raises(StorageIOError):
        write(volume, REPORT, b"new content")
    assert snapshot(volume) == before
    write(volume, REPORT, b"new content")  # the failure only affected one write
    assert read(volume, REPORT) == b"new content"


def test_scenario_b_bis_crash_inside_the_write_block(volume: FakeVolumeAdapter) -> None:
    before = snapshot(volume)
    with pytest.raises(RuntimeError), volume.open_write(REPORT) as stream:
        stream.write(b"partial")
        raise RuntimeError("Program crashed")
    assert snapshot(volume) == before


def test_scenario_c_full_disk(volume: FakeVolumeAdapter) -> None:
    before = snapshot(volume)
    with pytest.raises(InsufficientSpaceError):
        write(volume, make_relative_path("Documents/big.bin"), b"x" * 200)
    with pytest.raises(InsufficientSpaceError):
        write(volume, REPORT, b"x" * 101)
    assert snapshot(volume) == before


def test_scenario_c_bis_overwrite_counts_freed_space(volume: FakeVolumeAdapter) -> None:
    write(volume, REPORT, b"x" * 100)  # replaces the 8 bytes: exactly full, allowed
    assert volume.free_bytes == 0


def test_scenario_d_corrupted_read(volume: FakeVolumeAdapter) -> None:
    volume.corrupt_next_read()
    damaged = read(volume, REPORT)
    assert damaged != b"original"
    assert len(damaged) == len(b"original")
    assert read(volume, REPORT) == b"original"  # stored data was never changed


def test_scenario_d_bis_read_failure(volume: FakeVolumeAdapter) -> None:
    volume.fail_next_read()
    with pytest.raises(StorageIOError):
        read(volume, REPORT)
    assert read(volume, REPORT) == b"original"


def test_scenario_e_read_only(volume: FakeVolumeAdapter) -> None:
    before = snapshot(volume)
    volume.set_read_only(True)
    with pytest.raises(ReadOnlyVolumeError):
        write(volume, REPORT, b"new")
    with pytest.raises(ReadOnlyVolumeError):
        volume.remove_file(REPORT)
    with pytest.raises(ReadOnlyVolumeError):
        volume.create_directory(make_relative_path("New"))
    assert read(volume, REPORT) == b"original"  # reading is still allowed
    volume.set_read_only(False)
    assert snapshot(volume) == before


def test_setup_helper_refuses_file_over_directory(volume: FakeVolumeAdapter) -> None:
    with pytest.raises(InvalidOperationError):
        volume.add_file(make_relative_path("Documents"), b"x")


def test_missing_file(volume: FakeVolumeAdapter) -> None:
    with pytest.raises(EntryNotFoundError):
        read(volume, make_relative_path("Documents/missing.txt"))
