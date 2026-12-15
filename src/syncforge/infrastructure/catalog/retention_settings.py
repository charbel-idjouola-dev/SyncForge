"""The retention rules chosen in Réglages, for every drive (D09-f). Default: D03-a."""

import sqlite3
from datetime import datetime, timedelta

from syncforge.domain.retention import DEFAULT_POLICY, RetentionPolicy
from syncforge.infrastructure.catalog.database import to_micros
from syncforge.infrastructure.catalog.volumes import guarded_transaction

FOREVER = timedelta.max
"""A weekly version is kept for ever: nothing past the daily period becomes prunable
except the extra versions of a week."""


def load_policy(db: sqlite3.Connection) -> RetentionPolicy:
    row = db.execute(
        "SELECT keep_all_days, daily_days, weekly_days FROM retention_settings WHERE id = 1"
    ).fetchone()
    if row is None:
        return DEFAULT_POLICY
    keep_all, daily, weekly = row
    return RetentionPolicy(
        keep_all=timedelta(days=int(keep_all)),
        daily=timedelta(days=int(daily)),
        weekly=FOREVER if weekly is None else timedelta(days=int(weekly)),
    )


def save_policy(db: sqlite3.Connection, policy: RetentionPolicy, *, at: datetime) -> None:
    weekly = None if policy.weekly == FOREVER else policy.weekly.days
    with guarded_transaction(db):
        db.execute(
            "INSERT INTO retention_settings (id, keep_all_days, daily_days, weekly_days,"
            " changed_at) VALUES (1, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET"
            " keep_all_days = excluded.keep_all_days, daily_days = excluded.daily_days,"
            " weekly_days = excluded.weekly_days, changed_at = excluded.changed_at",
            (policy.keep_all.days, policy.daily.days, weekly, to_micros(at)),
        )
