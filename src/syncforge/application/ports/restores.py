"""Journal of restores (D08.8)."""

from datetime import datetime
from typing import Protocol

from syncforge.domain.enums import OperationStatus
from syncforge.domain.identifiers import BackupSetId, OperationId
from syncforge.domain.restores import RestoredItem


class RestoreLog(Protocol):
    def begin_restore(self, set_id: BackupSetId | None, *, at: datetime) -> OperationId: ...

    def record_restored(self, operation_id: OperationId, item: RestoredItem) -> None: ...

    def finish_restore(
        self, operation_id: OperationId, status: OperationStatus, *, at: datetime, note: str | None
    ) -> None: ...
