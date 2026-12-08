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


class Confidence(StrEnum):
    """How sure SyncForge is about an identification (D07.6)."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class IdentificationVerdict(StrEnum):
    """Outcome of identifying one connected volume (D05)."""

    RECOGNIZED = "recognized"
    HINTS_CHANGED = "hints_changed"
    DUPLICATE = "duplicate"
    UNKNOWN_MANIFEST = "unknown_manifest"
    CORRUPTED = "corrupted"
    UNSUPPORTED = "unsupported"
    HINTS_MATCH = "hints_match"
    AMBIGUOUS = "ambiguous"
    NEW_VOLUME = "new_volume"


class VolumeEventKind(StrEnum):
    """Entries of a volume's history (append-only in the catalog)."""

    ENROLLED = "enrolled"
    SEEN = "seen"
    LABEL_CHANGED = "label_changed"
    IDENTITY_RESTORED = "identity_restored"
    STATE_CHANGED = "state_changed"


class ScanVerdict(StrEnum):
    """What a scan concluded for one path (D04)."""

    NEW = "new"
    UNCHANGED = "unchanged"
    MODIFIED = "modified"
    MISSING = "missing"
    MOVED = "moved"
    UNREADABLE = "unreadable"


class HashSource(StrEnum):
    COMPUTED = "computed"
    REUSED = "reused"


class ScanStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    INTERRUPTED = "interrupted"
    FAILED = "failed"


class OperationStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"


class BackupItemStatus(StrEnum):
    """Outcome of one file in a backup run (D06.8)."""

    COPIED = "copied"
    UNCHANGED = "unchanged"
    UNSTABLE = "unstable"
    ERROR = "error"
    KEPT = "kept"
    MOVED = "moved"
    TRASHED = "trashed"


class SetPolicy(StrEnum):
    """What a destination keeps for a source folder (D02.7)."""

    VERSIONED = "versioned"
    """Versioned backup: deletions on the source never reach the destination."""
    MIRROR = "mirror"
    """Mirror: the destination follows the source; deletions go to the trash after a yes."""


class SpaceLevel(StrEnum):
    """How full a backup volume is (D03.7)."""

    NORMAL = "normal"
    INFORMATION = "information"
    WARNING = "warning"
    CRITICAL = "critical"


class RetentionVerdict(StrEnum):
    """Why an older copy is kept, or that it may be deleted (D03.2)."""

    CURRENT = "current"
    PROTECTED = "protected"
    RECENT = "recent"
    DAILY = "daily"
    WEEKLY = "weekly"
    PRUNABLE = "prunable"


class RestoreAction(StrEnum):
    """What a restore plans for one file (D08.7)."""

    CREATE = "create"
    REPLACE = "replace"
    IDENTICAL = "identical"
    BLOCKED = "blocked"


class RestoreItemStatus(StrEnum):
    """Outcome of one file in a restore (D08.6, D08.8)."""

    RESTORED = "restored"
    IDENTICAL = "identical"
    BLOCKED = "blocked"
    ERROR = "error"


class ScheduleKind(StrEnum):
    BACKUP = "backup"
    """Run a backup set (versioned backup or mirror)."""
    VERIFY = "verify"
    """Read back every copy of a volume and check its SHA-256 (D04.2)."""


class CopyCheck(StrEnum):
    """Result of reading back one stored copy (D04.2)."""

    VERIFIED = "verified"
    DAMAGED = "damaged"
    MISSING = "missing"
