"""Gather the Rapports page (milestone 09 p, D09.6, D09-j). Reads only, but for saving
the report the person asked for."""

import sqlite3
from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import syncforge
from syncforge.application.errors import SyncForgeError
from syncforge.application.history import Period, start_of
from syncforge.application.ports.volumes import VolumeProbe
from syncforge.application.reports import Decision, PeriodReport, summarise
from syncforge.infrastructure.catalog.database import open_catalog
from syncforge.infrastructure.catalog.decision_log import SqliteDecisionLog
from syncforge.infrastructure.drives import load_drives
from syncforge.infrastructure.history import History
from syncforge.infrastructure.protected_data import ProtectedData


class NotPossible(SyncForgeError):
    """Said to the person as it is."""


class Reports:
    def __init__(
        self,
        catalog_path: Path,
        probe: VolumeProbe,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._catalog_path = catalog_path
        self._probe = probe
        self._clock = clock
        self._history = History(catalog_path, clock=clock)
        self._protected = ProtectedData(catalog_path, clock=clock)

    @contextmanager
    def _db(self) -> Generator[sqlite3.Connection]:
        db = open_catalog(self._catalog_path, application_version=syncforge.__version__)
        try:
            yield db
        finally:
            db.close()

    def decisions(self, period: Period) -> list[Decision]:
        with self._db() as db:
            return SqliteDecisionLog(db).since(start_of(period, self._clock()))

    def summary(self, period: Period) -> PeriodReport:
        now = self._clock()
        start = start_of(period, now)
        events = self._history.events(start)
        folders = self._protected.folders()
        with self._db() as db:
            drives = load_drives(db, self._probe, now)
            decisions = SqliteDecisionLog(db).since(start)
        return summarise(period, start, now, events, folders, drives, decisions)

    @staticmethod
    def save(destination: Path, text: str) -> Path:
        """Write the report the person asked for; never over a folder."""
        if destination.is_dir():
            raise NotPossible(f"{destination} est un dossier.")
        try:
            destination.write_text(text, encoding="utf-8")
        except OSError as error:
            raise NotPossible(f"Enregistrement impossible : {error.strerror or error}.") from error
        return destination
