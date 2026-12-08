"""Catalog file: creation, migrations, transactions, backups and schema rules."""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import pytest

from syncforge.application.errors import CatalogError, UnsupportedCatalogVersionError
from syncforge.infrastructure.catalog import database
from syncforge.infrastructure.catalog.database import (
    backup_catalog,
    catalog_id,
    from_micros,
    open_catalog,
    schema_version,
    to_micros,
    transaction,
)
from syncforge.infrastructure.catalog.schema import LATEST_SCHEMA_VERSION

pytestmark = pytest.mark.integration
NOW = datetime(2026, 12, 8, 15, 30, 0, 123456, tzinfo=UTC)
VOLUME_ID = "11111111-1111-1111-1111-111111111111"


def open_at(path: Path) -> sqlite3.Connection:
    return open_catalog(path, application_version="0.3.0", clock=lambda: NOW)


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "SyncForge" / "catalog.sqlite3"


@pytest.fixture
def catalog(path: Path) -> Iterator[sqlite3.Connection]:
    connection = open_at(path)
    yield connection
    connection.close()


def add_volume(connection: sqlite3.Connection, volume_id: str = VOLUME_ID) -> None:
    connection.execute(
        "INSERT INTO volumes (id, label, state, enrolled_at) VALUES (?, 'KEY', 'online', 0)",
        (volume_id,),
    )


def test_new_catalog_is_created_at_latest_version(catalog: sqlite3.Connection, path: Path) -> None:
    assert path.is_file()
    assert schema_version(catalog) == LATEST_SCHEMA_VERSION
    assert isinstance(catalog_id(catalog), UUID)
    rows = dict(catalog.execute("SELECT key, value FROM catalog_info").fetchall())
    assert rows["created_by"] == "0.3.0"
    assert from_micros(int(rows["created_at"])) == NOW


def test_pragmas(catalog: sqlite3.Connection) -> None:
    assert catalog.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert catalog.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert catalog.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL


def test_reopening_keeps_identity_and_makes_no_backup(path: Path) -> None:
    first = open_at(path)
    identity = catalog_id(first)
    first.close()
    second = open_at(path)
    assert catalog_id(second) == identity
    second.close()
    assert not list(path.parent.glob("*.bak"))


def test_newer_catalog_is_refused(path: Path) -> None:
    connection = open_at(path)
    connection.execute(f"PRAGMA user_version = {LATEST_SCHEMA_VERSION + 1}")
    connection.close()
    with pytest.raises(UnsupportedCatalogVersionError):
        open_at(path)


def test_migration_of_existing_data_makes_a_checked_backup(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = open_at(path)
    add_volume(connection)
    connection.close()
    extra = "CREATE TABLE notes (id INTEGER PRIMARY KEY, text TEXT NOT NULL) STRICT;"
    monkeypatch.setattr(database, "MIGRATIONS", (*database.MIGRATIONS, extra))
    monkeypatch.setattr(database, "LATEST_SCHEMA_VERSION", LATEST_SCHEMA_VERSION + 1)
    migrated = open_at(path)
    assert schema_version(migrated) == LATEST_SCHEMA_VERSION + 1
    migrated.execute("INSERT INTO notes (text) VALUES ('ok')")
    migrated.close()
    backup = path.with_name(f"{path.name}.before-v{LATEST_SCHEMA_VERSION + 1}.bak")
    with sqlite3.connect(backup) as old:
        assert old.execute("PRAGMA user_version").fetchone()[0] == LATEST_SCHEMA_VERSION
        assert old.execute("SELECT id FROM volumes").fetchall() == [(VOLUME_ID,)]
    old.close()


def test_failed_migration_changes_nothing(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    open_at(path).close()
    broken = "CREATE TABLE notes (id INTEGER PRIMARY KEY) STRICT;\nINSERT INTO missing VALUES (1);"
    monkeypatch.setattr(database, "MIGRATIONS", (*database.MIGRATIONS, broken))
    monkeypatch.setattr(database, "LATEST_SCHEMA_VERSION", LATEST_SCHEMA_VERSION + 1)
    with pytest.raises(CatalogError):
        open_at(path)
    with sqlite3.connect(path) as check:
        assert check.execute("PRAGMA user_version").fetchone()[0] == LATEST_SCHEMA_VERSION
        tables = {row[0] for row in check.execute("SELECT name FROM sqlite_schema")}
        assert "notes" not in tables
    check.close()


def test_transaction_rolls_back_on_error(catalog: sqlite3.Connection) -> None:
    class Stop(Exception):
        pass

    with pytest.raises(Stop), transaction(catalog):
        add_volume(catalog)
        raise Stop
    assert catalog.execute("SELECT count(*) FROM volumes").fetchone()[0] == 0
    with transaction(catalog):
        add_volume(catalog)
    assert catalog.execute("SELECT count(*) FROM volumes").fetchone()[0] == 1


def test_backup_is_checked_and_never_overwrites(
    catalog: sqlite3.Connection, tmp_path: Path
) -> None:
    add_volume(catalog)
    target = tmp_path / "copy.sqlite3"
    backup_catalog(catalog, target)
    with sqlite3.connect(target) as copy:
        assert copy.execute("SELECT id FROM volumes").fetchall() == [(VOLUME_ID,)]
    copy.close()
    with pytest.raises(CatalogError):
        backup_catalog(catalog, target)
    assert not list(tmp_path.glob("*.part"))


def test_unopenable_path(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(CatalogError):
        open_at(blocker / "catalog.sqlite3")


def test_volume_events_are_append_only(catalog: sqlite3.Connection) -> None:
    add_volume(catalog)
    catalog.execute(
        "INSERT INTO volume_events (volume_id, occurred_at, kind) VALUES (?, 0, 'enrolled')",
        (VOLUME_ID,),
    )
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        catalog.execute("UPDATE volume_events SET kind = 'seen'")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        catalog.execute("DELETE FROM volume_events")


def test_foreign_keys_are_enforced(catalog: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        catalog.execute(
            "INSERT INTO volume_events (volume_id, occurred_at, kind) VALUES (?, 0, 'seen')",
            ("22222222-2222-2222-2222-222222222222",),
        )


@pytest.mark.parametrize(
    "sha256",
    ["A" * 64, "a" * 63, "g" * 64, "a" * 65],
)
def test_invalid_hashes_are_refused(catalog: sqlite3.Connection, sha256: str) -> None:
    catalog.execute(
        "INSERT INTO file_identities (id, created_at) VALUES (?, 0)",
        ("33333333-3333-3333-3333-333333333333",),
    )
    with pytest.raises(sqlite3.IntegrityError):
        catalog.execute(
            "INSERT INTO file_versions (id, file_id, size_bytes, sha256, created_at)"
            " VALUES ('44444444-4444-4444-4444-444444444444',"
            " '33333333-3333-3333-3333-333333333333', 1, ?, 0)",
            (sha256,),
        )


def test_same_content_may_belong_to_two_files(catalog: sqlite3.Connection) -> None:
    sha = "ab" * 32
    for index in (1, 2):
        file_id = f"{index}" * 8 + "-0000-0000-0000-" + "0" * 12
        version_id = f"{index}" * 8 + "-1111-1111-1111-" + "1" * 12
        catalog.execute("INSERT INTO file_identities (id, created_at) VALUES (?, 0)", (file_id,))
        catalog.execute(
            "INSERT INTO file_versions (id, file_id, size_bytes, sha256, created_at)"
            " VALUES (?, ?, 10, ?, 0)",
            (version_id, file_id, sha),
        )
    count = catalog.execute("SELECT count(*) FROM file_versions WHERE sha256 = ?", (sha,))
    assert count.fetchone()[0] == 2


def test_running_scan_has_no_end_and_finished_scan_has_one(catalog: sqlite3.Connection) -> None:
    add_volume(catalog)
    insert = (
        "INSERT INTO scans (id, volume_id, root_path, started_at, finished_at, status)"
        " VALUES (?, ?, '.', 0, ?, ?)"
    )
    catalog.execute(insert, ("55555555-5555-5555-5555-555555555555", VOLUME_ID, None, "running"))
    with pytest.raises(sqlite3.IntegrityError):
        catalog.execute(insert, ("66666666-6666-6666-6666-666666666666", VOLUME_ID, 5, "running"))
    with pytest.raises(sqlite3.IntegrityError):
        catalog.execute(
            insert, ("77777777-7777-7777-7777-777777777777", VOLUME_ID, None, "completed")
        )


def test_time_conversion() -> None:
    assert to_micros(datetime(1970, 1, 1, tzinfo=UTC)) == 0
    assert from_micros(to_micros(NOW)) == NOW
    benin = timezone(timedelta(hours=1))
    assert to_micros(datetime(2026, 12, 8, 16, 30, tzinfo=benin)) == to_micros(
        datetime(2026, 12, 8, 15, 30, tzinfo=UTC)
    )
    with pytest.raises(ValueError, match="time zone"):
        to_micros(datetime(2026, 12, 8))


def test_real_upgrade_from_version_1_keeps_data_and_makes_a_backup(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(database, "MIGRATIONS", database.MIGRATIONS[:1])
        patch.setattr(database, "LATEST_SCHEMA_VERSION", 1)
        old = open_at(path)
        add_volume(old)
        old.close()
    upgraded = open_at(path)
    assert schema_version(upgraded) == LATEST_SCHEMA_VERSION
    assert upgraded.execute("SELECT id FROM volumes").fetchall() == [(VOLUME_ID,)]
    upgraded.execute("SELECT count(*) FROM backup_sets").fetchone()
    upgraded.close()
    assert path.with_name(f"{path.name}.before-v{LATEST_SCHEMA_VERSION}.bak").is_file()


def test_upgrade_to_version_4_keeps_operation_items(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(database, "MIGRATIONS", database.MIGRATIONS[:3])
        patch.setattr(database, "LATEST_SCHEMA_VERSION", 3)
        old = open_at(path)
        add_volume(old)
        old.execute(
            "INSERT INTO backup_sets (id, name, source_root, destination_volume_id,"
            " destination_root, created_at) VALUES (?, 'Docs', 'C:\\Docs', ?, 'B/Docs', 0)",
            ("22222222-2222-2222-2222-222222222222", VOLUME_ID),
        )
        old.execute(
            "INSERT INTO operations (id, kind, set_id, started_at, finished_at, status)"
            " VALUES (?, 'backup', ?, 0, 1, 'completed')",
            ("33333333-3333-3333-3333-333333333333", "22222222-2222-2222-2222-222222222222"),
        )
        old.execute(
            "INSERT INTO operation_items (operation_id, path, status, bytes_copied)"
            " VALUES (?, 'a.txt', 'copied', 5)",
            ("33333333-3333-3333-3333-333333333333",),
        )
        old.close()
    upgraded = open_at(path)
    assert upgraded.execute(
        "SELECT path, status, bytes_copied FROM operation_items"
    ).fetchall() == [("a.txt", "copied", 5)]
    assert upgraded.execute("SELECT policy FROM backup_sets").fetchall() == [("versioned",)]
    upgraded.execute(
        "INSERT INTO operation_items (operation_id, path, status) VALUES (?, 'b.txt', 'moved')",
        ("33333333-3333-3333-3333-333333333333",),
    )
    assert upgraded.execute("PRAGMA foreign_key_check").fetchall() == []
    upgraded.close()


def test_v7_keeps_the_automatic_tasks_of_v6(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(database, "MIGRATIONS", database.MIGRATIONS[:6])
    monkeypatch.setattr(database, "LATEST_SCHEMA_VERSION", 6)
    connection = open_at(path)
    add_volume(connection)
    connection.execute(
        "INSERT INTO schedules (kind, volume_id, period_seconds, created_at, last_run_at,"
        " last_status) VALUES ('verify', ?, 604800, 1, 2, 'completed')",
        (VOLUME_ID,),
    )
    connection.close()
    monkeypatch.undo()
    migrated = open_at(path)
    assert schema_version(migrated) == LATEST_SCHEMA_VERSION
    assert migrated.execute(
        "SELECT kind, pair_id, period_seconds, last_status FROM schedules"
    ).fetchall() == [("verify", None, 604800, "completed")]
    assert migrated.execute("PRAGMA foreign_key_check").fetchall() == []
    migrated.close()
