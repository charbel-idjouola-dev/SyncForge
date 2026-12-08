"""Automatic tasks and when they are due (D07.3, D07.4, D07-c, D07-d)."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from syncforge.domain.enums import ScheduleKind
from syncforge.domain.errors import InvalidEntityStateError
from syncforge.domain.identifiers import BackupSetId, SyncPairId, VolumeId

DEFAULT_BACKUP_PERIOD = timedelta(days=1)
DEFAULT_VERIFY_PERIOD = timedelta(days=7)
MINIMUM_PERIOD = timedelta(hours=1)
_PERIOD = re.compile(r"^(?P<count>[1-9]\d*)(?P<unit>[hd])$")


def parse_period(text: str) -> timedelta:
    """``6h``, ``1d``, ``7d``... at least one hour."""
    match = _PERIOD.match(text.strip().lower())
    if match is None:
        raise InvalidEntityStateError(
            "A period is a number followed by h or d, for example 6h or 7d."
        )
    count = int(match["count"])
    period = timedelta(hours=count) if match["unit"] == "h" else timedelta(days=count)
    if period < MINIMUM_PERIOD:
        raise InvalidEntityStateError("A period is at least one hour.")
    return period


def format_period(period: timedelta) -> str:
    hours = int(period.total_seconds()) // 3600
    return f"{hours // 24}d" if hours % 24 == 0 else f"{hours}h"


@dataclass(frozen=True, slots=True)
class Schedule:
    id: int
    kind: ScheduleKind
    set_id: BackupSetId | None
    volume_id: VolumeId
    period: timedelta
    last_run_at: datetime | None
    last_status: str | None
    pair_id: SyncPairId | None = None

    def __post_init__(self) -> None:
        if (self.kind is ScheduleKind.BACKUP) != (self.set_id is not None):
            raise InvalidEntityStateError("A backup task names its backup; a check task does not.")
        if (self.kind is ScheduleKind.SYNC) != (self.pair_id is not None):
            raise InvalidEntityStateError("A synchronisation task names its pair.")
        if self.period < MINIMUM_PERIOD:
            raise InvalidEntityStateError("A period is at least one hour.")

    def is_due(self, now: datetime) -> bool:
        return self.last_run_at is None or self.last_run_at + self.period <= now

    def missed(self, now: datetime) -> int:
        """Whole periods missed beyond the one due now (D07.4): reported, run only once."""
        if self.last_run_at is None:
            return 0
        late = now - (self.last_run_at + self.period)
        return max(0, int(late / self.period))
