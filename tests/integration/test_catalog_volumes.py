"""Volume registry on SQLite, and identity restoration end to end."""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from syncforge.application.errors import (
    CatalogError,
    EntryAlreadyExistsError,
    EntryNotFoundError,
    InvalidOperationError,
)
from syncforge.application.volumes.enrollment import enroll_volume, read_manifest
from syncforge.application.volumes.manifest_codec import MANIFEST_PATH
from syncforge.application.volumes.restoration import restore_identity
from syncforge.domain.enums import IdentificationVerdict, VolumeEventKind, VolumeState
from syncforge.domain.identifiers import VolumeId, new_volume_id
from syncforge.domain.volumes import ManifestValid, SystemHints, VolumeObservation
from syncforge.engines.volume_identity import Identification, identify_volumes
from syncforge.infrastructure.catalog.database import catalog_id, open_catalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.testing.fake_volume import FakeVolumeAdapter

pytestmark = pytest.mark.integration
HINTS = SystemHints("C052-0E64", "FAT32", 4_000_000_000)
T0 = datetime(2026, 12, 8, 16, 0, tzinfo=UTC)


@pytest.fixture
def db(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = open_catalog(tmp_path / "catalog.sqlite3", application_version="0.3.0")
    yield connection
    connection.close()


@pytest.fixture
def registry(db: sqlite3.Connection) -> SqliteVolumeRegistry:
    return SqliteVolumeRegistry(db)


def enrol(registry: SqliteVolumeRegistry, volume_id: VolumeId | None = None) -> VolumeId:
    volume_id = volume_id or new_volume_id()
    registry.enrol(volume_id, label="KEY", hints=HINTS, mount_point="D:\\", at=T0)
    return volume_id


def test_enrol_and_read_back(registry: SqliteVolumeRegistry) -> None:
    volume_id = enrol(registry)
    record = registry.get(volume_id)
    assert record is not None
    assert (record.label, record.state, record.recorded_hints) == ("KEY", VolumeState.ONLINE, HINTS)
    assert (record.enrolled_at, record.last_seen_at, record.last_mount_point) == (T0, T0, "D:\\")
    assert registry.known_volumes() == (record.as_known(),)
    (event,) = registry.events(volume_id)
    assert event.kind is VolumeEventKind.ENROLLED
    assert dict(event.details) == {"mount_point": "D:\\"}


def test_same_identity_cannot_be_enrolled_twice(registry: SqliteVolumeRegistry) -> None:
    volume_id = enrol(registry)
    with pytest.raises(EntryAlreadyExistsError):
        enrol(registry, volume_id)
    assert len(registry.events(volume_id)) == 1


def test_seen_records_only_changes(registry: SqliteVolumeRegistry) -> None:
    volume_id = enrol(registry)
    later = T0 + timedelta(hours=1)
    registry.record_seen(volume_id, label="KEY", mount_point="D:\\", at=later)
    assert len(registry.events(volume_id)) == 1
    registry.record_seen(volume_id, label="RENAMED", mount_point="E:\\", at=later)
    kinds = [event.kind for event in registry.events(volume_id)]
    assert kinds == [VolumeEventKind.ENROLLED, VolumeEventKind.SEEN, VolumeEventKind.LABEL_CHANGED]
    renamed = registry.events(volume_id)[-1]
    assert dict(renamed.details) == {"new": "RENAMED", "old": "KEY"}
    record = registry.get(volume_id)
    assert record is not None
    assert (record.label, record.last_mount_point, record.last_seen_at) == (
        "RENAMED",
        "E:\\",
        later,
    )


def test_unknown_volume(registry: SqliteVolumeRegistry) -> None:
    missing = new_volume_id()
    assert registry.get(missing) is None
    with pytest.raises(EntryNotFoundError):
        registry.record_seen(missing, label="X", mount_point="D:\\", at=T0)
    assert registry.events(missing) == ()


def test_registry_survives_reopening(tmp_path: Path) -> None:
    path = tmp_path / "catalog.sqlite3"
    first = open_catalog(path, application_version="0.3.0")
    volume_id = enrol(SqliteVolumeRegistry(first))
    first.close()
    second = open_catalog(path, application_version="0.3.0")
    assert SqliteVolumeRegistry(second).get(volume_id) is not None
    second.close()


def test_closed_connection_becomes_catalog_error(db: sqlite3.Connection) -> None:
    registry = SqliteVolumeRegistry(db)
    db.close()
    with pytest.raises(CatalogError):
        registry.known_volumes()
    with pytest.raises(CatalogError):
        enrol(registry)


# ----- Identity restoration -------------------------------------------------------


def identify(fs: FakeVolumeAdapter, registry: SqliteVolumeRegistry) -> Identification:
    observation = VolumeObservation("D:\\", "KEY", HINTS, read_manifest(fs))
    (result,) = identify_volumes([observation], registry.known_volumes())
    return result


def prepared_key(registry: SqliteVolumeRegistry) -> tuple[FakeVolumeAdapter, VolumeId]:
    fs = FakeVolumeAdapter(new_volume_id())
    manifest = enroll_volume(fs, HINTS, now=lambda: T0, application_version="0.3.0")
    registry.enrol(manifest.volume_id, label="KEY", hints=HINTS, mount_point="D:\\", at=T0)
    return fs, manifest.volume_id


def restore(
    fs: FakeVolumeAdapter, registry: SqliteVolumeRegistry, db: sqlite3.Connection, chosen: VolumeId
) -> None:
    restore_identity(
        fs,
        identify(fs, registry),
        registry,
        confirmed_identity=chosen,
        now=lambda: T0 + timedelta(days=1),
        application_version="0.3.0",
        catalog_id=catalog_id(db),
    )


def test_deleted_manifest_gets_its_previous_identity_back(
    registry: SqliteVolumeRegistry, db: sqlite3.Connection
) -> None:
    fs, volume_id = prepared_key(registry)
    fs.remove_file(MANIFEST_PATH)
    assert identify(fs, registry).verdict is IdentificationVerdict.HINTS_MATCH

    restore(fs, registry, db, volume_id)

    reading = read_manifest(fs)
    assert isinstance(reading, ManifestValid)
    assert reading.manifest.volume_id == volume_id
    assert reading.manifest.catalog_id == catalog_id(db)
    assert identify(fs, registry).verdict is IdentificationVerdict.RECOGNIZED
    kinds = [event.kind for event in registry.events(volume_id)]
    assert kinds == [VolumeEventKind.ENROLLED, VolumeEventKind.IDENTITY_RESTORED]


def test_restoration_refused_when_the_volume_is_recognised(
    registry: SqliteVolumeRegistry, db: sqlite3.Connection
) -> None:
    fs, volume_id = prepared_key(registry)
    with pytest.raises(InvalidOperationError):
        restore(fs, registry, db, volume_id)


def test_restoration_refused_for_another_identity(
    registry: SqliteVolumeRegistry, db: sqlite3.Connection
) -> None:
    fs, _ = prepared_key(registry)
    fs.remove_file(MANIFEST_PATH)
    with pytest.raises(InvalidOperationError):
        restore(fs, registry, db, new_volume_id())
    assert not isinstance(read_manifest(fs), ManifestValid)


def test_restoration_refused_if_a_manifest_appeared(
    registry: SqliteVolumeRegistry, db: sqlite3.Connection
) -> None:
    fs, volume_id = prepared_key(registry)
    fs.remove_file(MANIFEST_PATH)
    identification = identify(fs, registry)
    fs.add_file(MANIFEST_PATH, b"written meanwhile")
    with pytest.raises(InvalidOperationError):
        restore_identity(
            fs,
            identification,
            registry,
            confirmed_identity=volume_id,
            now=lambda: T0,
            application_version="0.3.0",
            catalog_id=None,
        )
    with fs.open_read(MANIFEST_PATH) as stream:
        assert stream.read() == b"written meanwhile"
