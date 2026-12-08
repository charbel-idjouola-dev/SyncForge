"""Catalog contract used by the backup engine."""

from collections.abc import Mapping
from datetime import datetime
from typing import Protocol

from syncforge.domain.backups import (
    BackedUpFile,
    BackupItem,
    BackupSet,
    MovedFile,
    TrackedFile,
)
from syncforge.domain.enums import OperationStatus
from syncforge.domain.identifiers import BackupSetId, OperationId
from syncforge.domain.paths import RelativePath


class BackupCatalog(Protocol):
    def tracked_files(self, set_id: BackupSetId) -> Mapping[RelativePath, TrackedFile]: ...

    def begin_operation(self, backup_set: BackupSet, *, at: datetime) -> OperationId:
        """Record a running backup. Older running backups of the set become failed."""
        ...

    def record_backed_up(
        self, operation_id: OperationId, item: BackedUpFile, *, at: datetime
    ) -> None:
        """Version, copies, tracking and operation item, in one transaction."""
        ...

    def record_move(self, operation_id: OperationId, move: MovedFile) -> None:
        """Tracking and copy path follow a move reproduced on the destination."""
        ...

    def record_trashed(
        self,
        operation_id: OperationId,
        path: RelativePath,
        *,
        copy: RelativePath,
        trash_copy: RelativePath,
        at: datetime,
    ) -> None:
        """A confirmed deletion: the copy was moved to the trash and is no longer tracked."""
        ...

    def record_item(self, operation_id: OperationId, item: BackupItem) -> None: ...

    def finish_operation(
        self, operation_id: OperationId, status: OperationStatus, *, at: datetime, note: str | None
    ) -> None: ...
