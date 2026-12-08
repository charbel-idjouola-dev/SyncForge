"""Strongly typed identifiers.

Each kind of identifier is a distinct type, so the type checker refuses, for
example, a ``VolumeId`` where a ``FileId`` is expected, even though both are UUIDs.
"""

from typing import NewType
from uuid import UUID, uuid4

FileId = NewType("FileId", UUID)
"""Identity of a logical file, independent of its content and location (D04)."""

FileVersionId = NewType("FileVersionId", UUID)
"""Identity of one content state of a file (D04)."""

StoredCopyId = NewType("StoredCopyId", UUID)
"""Identity of one physical copy of a version on a volume (D04)."""

VolumeId = NewType("VolumeId", UUID)
"""Identity of a storage volume, never its drive letter or label (D05)."""

TaskId = NewType("TaskId", UUID)
"""Identity of a task (backup, synchronization, restoration, integrity check)."""

ScanId = NewType("ScanId", UUID)
"""Identity of one scan of a folder on a volume."""

BackupSetId = NewType("BackupSetId", UUID)
SyncPairId = NewType("SyncPairId", UUID)
"""Identity of a backup set (one source folder to one destination folder)."""

OperationId = NewType("OperationId", UUID)
"""Identity of one operation performed by an engine."""


def new_file_id() -> FileId:
    return FileId(uuid4())


def new_file_version_id() -> FileVersionId:
    return FileVersionId(uuid4())


def new_stored_copy_id() -> StoredCopyId:
    return StoredCopyId(uuid4())


def new_volume_id() -> VolumeId:
    return VolumeId(uuid4())


def new_task_id() -> TaskId:
    return TaskId(uuid4())


def new_operation_id() -> OperationId:
    return OperationId(uuid4())


def new_scan_id() -> ScanId:
    return ScanId(uuid4())


def new_backup_set_id() -> BackupSetId:
    return BackupSetId(uuid4())


def new_sync_pair_id() -> SyncPairId:
    return SyncPairId(uuid4())
