"""Enrolment on the in-memory volume: manifest written, verified, never overwritten."""

from datetime import UTC, datetime

import pytest

from syncforge.application.errors import (
    EntryAlreadyExistsError,
    ReadOnlyVolumeError,
    StorageIOError,
)
from syncforge.application.volumes.enrollment import (
    README_PATH,
    enroll_volume,
    read_manifest,
)
from syncforge.application.volumes.manifest_codec import (
    MANIFEST_PATH,
    MANIFEST_TEMPORARY_PATH,
    encode_manifest,
)
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.paths import RelativePath, make_relative_path
from syncforge.domain.volumes import (
    ManifestCorrupted,
    ManifestMissing,
    ManifestValid,
    SystemHints,
)
from syncforge.infrastructure.testing.fake_volume import FakeVolumeAdapter

HINTS = SystemHints("1A2B-3C4D", "exFAT", 31_457_280_000)
NOW = datetime(2026, 12, 8, 14, 0, 30, 123456, tzinfo=UTC)


def clock() -> datetime:
    return NOW


def enroll(fs: FakeVolumeAdapter) -> ManifestValid:
    manifest = enroll_volume(fs, HINTS, now=clock, application_version="0.2.0")
    return ManifestValid(manifest)


@pytest.fixture
def fs() -> FakeVolumeAdapter:
    return FakeVolumeAdapter(new_volume_id())


def test_blank_volume_has_no_manifest(fs: FakeVolumeAdapter) -> None:
    assert read_manifest(fs) == ManifestMissing()


def test_enrolment_writes_a_valid_manifest(fs: FakeVolumeAdapter) -> None:
    written = enroll(fs)
    assert read_manifest(fs) == written
    assert written.manifest.recorded_hints == HINTS
    assert written.manifest.created_at == NOW.replace(microsecond=0)
    with fs.open_read(README_PATH) as stream:
        assert b"SyncForge" in stream.read()
    names = [str(e.path) for e in fs.list_directory(make_relative_path(".syncforge"))]
    assert str(MANIFEST_TEMPORARY_PATH) not in names


def test_chosen_identity_is_kept(fs: FakeVolumeAdapter) -> None:
    volume_id = new_volume_id()
    manifest = enroll_volume(fs, HINTS, now=clock, application_version="0.2.0", volume_id=volume_id)
    assert manifest.volume_id == volume_id


def test_enrolment_never_overwrites_a_manifest(fs: FakeVolumeAdapter) -> None:
    first = enroll(fs)
    with pytest.raises(EntryAlreadyExistsError):
        enroll(fs)
    assert read_manifest(fs) == first


def test_enrolment_never_overwrites_a_damaged_manifest(fs: FakeVolumeAdapter) -> None:
    fs.add_file(MANIFEST_PATH, b"garbage")
    with pytest.raises(EntryAlreadyExistsError):
        enroll(fs)
    with fs.open_read(MANIFEST_PATH) as stream:
        assert stream.read() == b"garbage"


def test_existing_readme_is_kept(fs: FakeVolumeAdapter) -> None:
    fs.add_file(README_PATH, b"mine")
    enroll(fs)
    with fs.open_read(README_PATH) as stream:
        assert stream.read() == b"mine"


def test_syncforge_entry_that_is_a_file(fs: FakeVolumeAdapter) -> None:
    fs.add_file(make_relative_path(".syncforge"), b"not a folder")
    assert isinstance(read_manifest(fs), ManifestCorrupted)
    with pytest.raises(EntryAlreadyExistsError):
        enroll(fs)


def test_manifest_path_that_is_a_folder(fs: FakeVolumeAdapter) -> None:
    fs.add_directory(MANIFEST_PATH)
    assert isinstance(read_manifest(fs), ManifestCorrupted)


def test_read_only_volume_is_not_enrolled(fs: FakeVolumeAdapter) -> None:
    fs.set_read_only(True)
    with pytest.raises(ReadOnlyVolumeError):
        enroll(fs)
    fs.set_read_only(False)
    assert read_manifest(fs) == ManifestMissing()


def test_failed_write_leaves_no_manifest(fs: FakeVolumeAdapter) -> None:
    fs.add_directory(make_relative_path(".syncforge"))
    fs.add_file(README_PATH, b"readme")
    fs.fail_next_write()
    with pytest.raises(StorageIOError):
        enroll(fs)
    assert read_manifest(fs) == ManifestMissing()


def test_corrupted_read_back_is_detected(fs: FakeVolumeAdapter) -> None:
    original_replace = fs.replace

    def replace_then_corrupt(source: RelativePath, destination: RelativePath) -> None:
        original_replace(source, destination)
        fs.corrupt_next_read()

    fs.replace = replace_then_corrupt  # type: ignore[method-assign]
    with pytest.raises(StorageIOError):
        enroll(fs)


def test_written_bytes_are_the_encoded_manifest(fs: FakeVolumeAdapter) -> None:
    written = enroll(fs)
    with fs.open_read(MANIFEST_PATH) as stream:
        assert stream.read() == encode_manifest(written.manifest)
