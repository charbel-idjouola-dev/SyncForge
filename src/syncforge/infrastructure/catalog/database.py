"""Opening, migrating and backing up the SQLite catalog.

* WAL journal, ``synchronous = FULL``, foreign keys enforced.
* Explicit transactions only (``autocommit=True`` plus ``BEGIN IMMEDIATE``):
  a failure rolls everything back.
* Each migration runs in its own transaction; a catalog holding data is copied
  with the SQLite backup API before being migrated; a newer catalog is refused.
* Backups use the SQLite backup API and are checked before being kept (D06.7).
"""

import os
import sqlite3
import uuid
from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from syncforge.application.errors import CatalogError, UnsupportedCatalogVersionError
from syncforge.infrastructure.catalog.schema import LATEST_SCHEMA_VERSION, MIGRATIONS

type Clock = Callable[[], datetime]


def to_micros(moment: datetime) -> int:
    """UTC microseconds since 1970, the time format of the catalog."""
    if moment.utcoffset() is None:
        raise ValueError("A catalog time must include a time zone.")
    delta = moment - datetime(1970, 1, 1, tzinfo=UTC)
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


def from_micros(value: int) -> datetime:
    seconds, micros = divmod(value, 1_000_000)
    return datetime.fromtimestamp(seconds, UTC).replace(microsecond=micros)


@contextmanager
def transaction(connection: sqlite3.Connection) -> Generator[sqlite3.Connection]:
    """Run a block as one SQLite transaction: committed only if it ends normally."""
    try:
        connection.execute("BEGIN IMMEDIATE")
    except sqlite3.Error as error:
        raise CatalogError(f"Could not start a catalog transaction: {error}") from error
    try:
        yield connection
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    try:
        connection.execute("COMMIT")
    except sqlite3.Error as error:
        connection.execute("ROLLBACK")
        raise CatalogError(f"Could not save the catalog change: {error}") from error


def schema_version(connection: sqlite3.Connection) -> int:
    row = connection.execute("PRAGMA user_version").fetchone()
    return int(row[0])


def backup_catalog(connection: sqlite3.Connection, destination: Path) -> None:
    """Copy the catalog with the SQLite backup API, check it, then keep it.

    The copy is written next to ``destination`` and renamed only once checked.
    An existing ``destination`` is never overwritten.
    """
    if destination.exists():
        raise CatalogError(f"A backup already exists at {destination}.")
    partial = destination.with_name(destination.name + ".part")
    partial.unlink(missing_ok=True)
    try:
        target = sqlite3.connect(partial)
        try:
            connection.backup(target)
            result = target.execute("PRAGMA integrity_check").fetchone()
        finally:
            target.close()
        if result is None or result[0] != "ok":
            raise CatalogError(f"The catalog backup failed its integrity check: {result}.")
        os.replace(partial, destination)
    except sqlite3.Error as error:
        raise CatalogError(f"Could not back up the catalog: {error}") from error
    except OSError as error:
        raise CatalogError(f"Could not write the catalog backup: {error}") from error
    finally:
        partial.unlink(missing_ok=True)


def _has_data(connection: sqlite3.Connection) -> bool:
    row = connection.execute(
        "SELECT count(*) FROM sqlite_schema WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchone()
    return int(row[0]) > 0


def _migrate(
    connection: sqlite3.Connection,
    path: Path,
    *,
    application_version: str,
    clock: Clock,
) -> None:
    current = schema_version(connection)
    if current > LATEST_SCHEMA_VERSION:
        raise UnsupportedCatalogVersionError(
            f"The catalog uses schema version {current}; this SyncForge supports up to "
            f"{LATEST_SCHEMA_VERSION}. Use a newer SyncForge."
        )
    if current == LATEST_SCHEMA_VERSION:
        return
    if _has_data(connection):
        backup_catalog(
            connection, path.with_name(f"{path.name}.before-v{LATEST_SCHEMA_VERSION}.bak")
        )
    for version in range(current + 1, LATEST_SCHEMA_VERSION + 1):
        with transaction(connection):
            for statement in _statements(MIGRATIONS[version - 1]):
                connection.execute(statement)
            if version == 1:
                connection.executemany(
                    "INSERT INTO catalog_info (key, value) VALUES (?, ?)",
                    [
                        ("catalog_id", str(uuid.uuid4())),
                        ("created_at", str(to_micros(clock()))),
                        ("created_by", application_version),
                    ],
                )
            connection.execute(f"PRAGMA user_version = {version}")


def _statements(script: str) -> list[str]:
    """Split a migration script into complete SQL statements (triggers included)."""
    statements: list[str] = []
    buffer = ""
    for line in script.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            if buffer.strip():
                statements.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        raise ValueError("A migration ends with an incomplete SQL statement.")
    return statements


def open_catalog(
    path: Path,
    *,
    application_version: str,
    clock: Clock = lambda: datetime.now(UTC),
) -> sqlite3.Connection:
    """Open (creating or migrating if needed) the catalog at ``path``."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path, autocommit=True)
    except (OSError, sqlite3.Error) as error:
        raise CatalogError(f"Could not open the catalog at {path}: {error}") from error
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = FULL")
        _migrate(connection, path, application_version=application_version, clock=clock)
    except sqlite3.Error as error:
        connection.close()
        raise CatalogError(f"Could not prepare the catalog at {path}: {error}") from error
    except BaseException:
        connection.close()
        raise
    return connection


def catalog_id(connection: sqlite3.Connection) -> uuid.UUID:
    row = connection.execute("SELECT value FROM catalog_info WHERE key = 'catalog_id'").fetchone()
    if row is None:
        raise CatalogError("The catalog has no identifier.")
    return uuid.UUID(str(row[0]))
