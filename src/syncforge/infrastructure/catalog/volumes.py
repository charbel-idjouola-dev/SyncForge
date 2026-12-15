"""SQLite implementation of ``VolumeRegistry``."""

import json
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from uuid import UUID

from syncforge.application.errors import CatalogError, EntryAlreadyExistsError, EntryNotFoundError
from syncforge.domain.enums import VolumeEventKind, VolumeState
from syncforge.domain.identifiers import VolumeId
from syncforge.domain.volumes import KnownVolume, SystemHints, VolumeEvent, VolumeRecord
from syncforge.infrastructure.catalog.database import from_micros, to_micros, transaction

_COLUMNS = (
    "id, label, state, recorded_serial, recorded_file_system, recorded_capacity_bytes,"
    " enrolled_at, last_seen_at, last_mount_point"
)

type Row = tuple[object, ...]


def _record(row: Row) -> VolumeRecord:
    (volume_id, label, state, serial, file_system, capacity, enrolled, seen, mount) = row
    return VolumeRecord(
        volume_id=VolumeId(UUID(str(volume_id))),
        label=str(label),
        state=VolumeState(str(state)),
        recorded_hints=SystemHints(
            volume_serial=None if serial is None else str(serial),
            file_system=None if file_system is None else str(file_system),
            capacity_bytes=None if capacity is None else int(str(capacity)),
        ),
        enrolled_at=from_micros(int(str(enrolled))),
        last_seen_at=None if seen is None else from_micros(int(str(seen))),
        last_mount_point=None if mount is None else str(mount),
    )


@contextmanager
def guarded_transaction(connection: sqlite3.Connection) -> Generator[None]:
    """A transaction whose SQLite failures become ``CatalogError``."""
    try:
        with transaction(connection):
            yield
    except sqlite3.Error as error:
        raise CatalogError(f"Could not update the catalog: {error}") from error


class SqliteVolumeRegistry:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection

    def known_volumes(self) -> tuple[KnownVolume, ...]:
        return tuple(record.as_known() for record in self._all())

    def all_records(self) -> tuple[VolumeRecord, ...]:
        return self._all()

    def get(self, volume_id: VolumeId) -> VolumeRecord | None:
        row = self._query_one(f"SELECT {_COLUMNS} FROM volumes WHERE id = ?", (str(volume_id),))
        return None if row is None else _record(row)

    def enrol(
        self,
        volume_id: VolumeId,
        *,
        label: str,
        hints: SystemHints,
        mount_point: str,
        at: datetime,
    ) -> None:
        with guarded_transaction(self._db):
            if self.get(volume_id) is not None:
                raise EntryAlreadyExistsError(f"Volume {volume_id} is already in the catalog.")
            moment = to_micros(at)
            self._db.execute(
                "INSERT INTO volumes (id, label, state, recorded_serial, recorded_file_system,"
                " recorded_capacity_bytes, enrolled_at, last_seen_at, last_mount_point)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(volume_id),
                    label,
                    VolumeState.ONLINE.value,
                    hints.volume_serial,
                    hints.file_system,
                    hints.capacity_bytes,
                    moment,
                    moment,
                    mount_point,
                ),
            )
            self._event(volume_id, VolumeEventKind.ENROLLED, moment, mount_point=mount_point)

    def record_seen(
        self, volume_id: VolumeId, *, label: str, mount_point: str, at: datetime
    ) -> None:
        with guarded_transaction(self._db):
            record = self._require(volume_id)
            moment = to_micros(at)
            if record.last_mount_point != mount_point:
                self._event(volume_id, VolumeEventKind.SEEN, moment, mount_point=mount_point)
            if self.owner_name(volume_id) is not None:
                label = record.label  # the name chosen in SyncForge wins (09 j)
            if record.label != label:
                self._event(
                    volume_id, VolumeEventKind.LABEL_CHANGED, moment, old=record.label, new=label
                )
            self._db.execute(
                "UPDATE volumes SET label = ?, last_seen_at = ?, last_mount_point = ?, state = ?"
                " WHERE id = ?",
                (label, moment, mount_point, VolumeState.ONLINE.value, str(volume_id)),
            )

    def owner_name(self, volume_id: VolumeId) -> str | None:
        """The name given in SyncForge, if any; otherwise the label read from the drive."""
        row = self._query_one("SELECT name FROM drive_names WHERE volume_id = ?", (str(volume_id),))
        return None if row is None else str(row[0])

    def rename(self, volume_id: VolumeId, name: str, *, at: datetime) -> None:
        """The name SyncForge shows for this drive. Nothing is written on the drive."""
        with guarded_transaction(self._db):
            record = self._require(volume_id)
            moment = to_micros(at)
            if record.label != name:
                self._event(
                    volume_id,
                    VolumeEventKind.LABEL_CHANGED,
                    moment,
                    old=record.label,
                    new=name,
                    by="owner",
                )
            self._db.execute(
                "INSERT INTO drive_names (volume_id, name, named_at) VALUES (?, ?, ?)"
                " ON CONFLICT (volume_id) DO UPDATE SET name = excluded.name,"
                " named_at = excluded.named_at",
                (str(volume_id), name, moment),
            )
            self._db.execute("UPDATE volumes SET label = ? WHERE id = ?", (name, str(volume_id)))

    def record_identity_restored(
        self, volume_id: VolumeId, *, hints: SystemHints, mount_point: str, at: datetime
    ) -> None:
        with guarded_transaction(self._db):
            self._require(volume_id)
            moment = to_micros(at)
            self._event(
                volume_id, VolumeEventKind.IDENTITY_RESTORED, moment, mount_point=mount_point
            )
            self._db.execute(
                "UPDATE volumes SET recorded_serial = ?, recorded_file_system = ?,"
                " recorded_capacity_bytes = ?, last_seen_at = ?, last_mount_point = ?, state = ?"
                " WHERE id = ?",
                (
                    hints.volume_serial,
                    hints.file_system,
                    hints.capacity_bytes,
                    moment,
                    mount_point,
                    VolumeState.ONLINE.value,
                    str(volume_id),
                ),
            )

    def events(self, volume_id: VolumeId) -> tuple[VolumeEvent, ...]:
        try:
            rows = self._db.execute(
                "SELECT kind, occurred_at, details FROM volume_events WHERE volume_id = ?"
                " ORDER BY occurred_at, id",
                (str(volume_id),),
            ).fetchall()
        except sqlite3.Error as error:
            raise CatalogError(f"Could not read the volume history: {error}") from error
        events: list[VolumeEvent] = []
        for kind, occurred, details in rows:
            data: dict[str, str] = json.loads(str(details))
            events.append(
                VolumeEvent(
                    kind=VolumeEventKind(str(kind)),
                    occurred_at=from_micros(int(str(occurred))),
                    details=tuple(sorted(data.items())),
                )
            )
        return tuple(events)

    # ----- Internals --------------------------------------------------------------

    def _all(self) -> tuple[VolumeRecord, ...]:
        try:
            rows = self._db.execute(
                f"SELECT {_COLUMNS} FROM volumes ORDER BY enrolled_at, id"
            ).fetchall()
        except sqlite3.Error as error:
            raise CatalogError(f"Could not read the volumes: {error}") from error
        return tuple(_record(row) for row in rows)

    def _query_one(self, sql: str, parameters: tuple[object, ...]) -> Row | None:
        try:
            return self._db.execute(sql, parameters).fetchone()
        except sqlite3.Error as error:
            raise CatalogError(f"Could not read the catalog: {error}") from error

    def _require(self, volume_id: VolumeId) -> VolumeRecord:
        record = self.get(volume_id)
        if record is None:
            raise EntryNotFoundError(f"Volume {volume_id} is not in the catalog.")
        return record

    def _event(
        self, volume_id: VolumeId, kind: VolumeEventKind, moment: int, **details: str
    ) -> None:
        self._db.execute(
            "INSERT INTO volume_events (volume_id, occurred_at, kind, details) VALUES (?, ?, ?, ?)",
            (str(volume_id), moment, kind.value, json.dumps(details, sort_keys=True)),
        )
