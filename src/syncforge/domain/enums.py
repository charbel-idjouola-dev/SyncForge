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
    TWO_WAY = "two_way"
    """Two-way synchronisation (sync pairs, milestone 06 b): only in recovery files."""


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
    SYNC = "sync"
    """Synchronise a computer folder and a drive in both directions (D02-d)."""


class CopyCheck(StrEnum):
    """Result of reading back one stored copy (D04.2)."""

    VERIFIED = "verified"
    DAMAGED = "damaged"
    MISSING = "missing"


class SyncAction(StrEnum):
    """What a two-way synchronisation does with one path (D02.4, D02-c, D02-d)."""

    NONE = "none"
    TO_KEY = "to_key"
    """New or modified on the computer: copied to the drive (old copy kept aside)."""
    TO_PC = "to_pc"
    """New or modified on the drive: copied to the computer (old file protected first)."""
    DELETE_ON_KEY = "delete_on_key"
    """Deleted on the computer: proposed; the drive copy goes to SyncForge Trash."""
    DELETE_ON_PC = "delete_on_pc"
    """Deleted on the drive: proposed; the computer file goes to Sync trash."""
    CONVERGED = "converged"
    """Same content on both sides: only the reference state is updated."""
    FORGET = "forget"
    """Deleted on both sides: the path is no longer followed."""
    CONFLICT = "conflict"
    """Changed differently on both sides: suspended until a person decides."""
    MOVE_ON_KEY = "move_on_key"
    """Moved or renamed on the computer, with certainty: renamed on the drive (D07-b)."""
    MOVE_ON_PC = "move_on_pc"
    """Moved or renamed on the drive, with certainty: renamed on the computer (D07-b)."""
    REPAIR_KEY = "repair_key"
    """The drive copy was found damaged (D04.2): copied again from the computer."""


class ConflictChoice(StrEnum):
    PC = "pc"
    KEY = "key"
    BOTH = "both"
