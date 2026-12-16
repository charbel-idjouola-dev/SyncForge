"""The person's decisions (catalog v14, milestone 09 p, D09.6). Append-only."""

import sqlite3
from datetime import datetime

from syncforge.application.reports import Decision, DecisionKind
from syncforge.infrastructure.catalog.database import from_micros, to_micros


class SqliteDecisionLog:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection

    def record(
        self,
        kind: DecisionKind,
        subject: str,
        *,
        at: datetime,
        detail: str | None = None,
        about_at: datetime | None = None,
    ) -> None:
        """Written at once, or with the caller's transaction when one is open."""
        self._db.execute(
            "INSERT INTO decision_log (at, kind, subject, detail, about_at) VALUES (?, ?, ?, ?, ?)",
            (
                to_micros(at),
                str(kind),
                subject,
                detail,
                None if about_at is None else to_micros(about_at),
            ),
        )

    def since(self, start: datetime | None) -> list[Decision]:
        rows = self._db.execute(
            "SELECT at, kind, subject, detail, about_at FROM decision_log"
            " WHERE at >= ? ORDER BY at DESC, id DESC",
            (0 if start is None else to_micros(start),),
        ).fetchall()
        return [
            Decision(
                from_micros(int(at)),
                DecisionKind(str(kind)),
                str(subject),
                None if detail is None else str(detail),
                None if about is None else from_micros(int(about)),
            )
            for at, kind, subject, detail, about in rows
        ]
