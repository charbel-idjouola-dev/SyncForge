"""Stable states and categories used across SyncForge."""

from enum import StrEnum


class FileKind(StrEnum):
    FILE = "file"
    DIRECTORY = "directory"


class VolumeState(StrEnum):
    """States of a storage volume (D05)."""

    ONLINE = "online"
    OFFLINE = "offline"
    IDENTIFICATION_PENDING = "identification_pending"
    IDENTITY_AMBIGUOUS = "identity_ambiguous"
    DEGRADED = "degraded"
    READ_ONLY = "read_only"
    REPLACED = "replaced"
    RETIRED = "retired"


class TaskKind(StrEnum):
    BACKUP = "backup"
    SYNCHRONIZATION = "synchronization"
    RESTORATION = "restoration"
    INTEGRITY_CHECK = "integrity_check"


class TaskState(StrEnum):
    """Lifecycle of a task. SUCCEEDED, FAILED and CANCELLED are terminal."""

    CREATED = "created"
    RUNNING = "running"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"
    SUCCEEDED = "succeeded"
    FAILED = "failed"

    @property
    def is_terminal(self) -> bool:
        return self in {TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED}
