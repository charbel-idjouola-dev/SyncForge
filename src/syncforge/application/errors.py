"""Errors seen by the application and, later, shown to the user.

Platform adapters translate technical exceptions (``PermissionError``, ``OSError``,
Windows error codes...) into these errors, keeping the original cause with
``raise ... from original``. Upper layers never need to know the platform.
"""

from enum import StrEnum


class ErrorCode(StrEnum):
    VOLUME_UNAVAILABLE = "volume_unavailable"
    VOLUME_READ_ONLY = "volume_read_only"
    ENTRY_NOT_FOUND = "entry_not_found"
    ENTRY_ALREADY_EXISTS = "entry_already_exists"
    PERMISSION_DENIED = "permission_denied"
    INSUFFICIENT_SPACE = "insufficient_space"
    OPERATION_CANCELLED = "operation_cancelled"
    IO_ERROR = "io_error"
    INVALID_OPERATION = "invalid_operation"
    CATALOG_ERROR = "catalog_error"
    CATALOG_VERSION_UNSUPPORTED = "catalog_version_unsupported"


class SyncForgeError(Exception):
    """Base class of every application-facing failure.

    ``recoverable`` says whether the same operation may succeed later without the
    user changing anything (for example once a drive is plugged back in). It is a
    hint for reports and future retry policies, not an automatic retry.
    """

    code: ErrorCode = ErrorCode.INVALID_OPERATION
    recoverable: bool = False

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class VolumeUnavailableError(SyncForgeError):
    code = ErrorCode.VOLUME_UNAVAILABLE
    recoverable = True


class ReadOnlyVolumeError(SyncForgeError):
    code = ErrorCode.VOLUME_READ_ONLY
    recoverable = False


class EntryNotFoundError(SyncForgeError):
    code = ErrorCode.ENTRY_NOT_FOUND
    recoverable = False


class EntryAlreadyExistsError(SyncForgeError):
    code = ErrorCode.ENTRY_ALREADY_EXISTS
    recoverable = False


class PermissionDeniedError(SyncForgeError):
    code = ErrorCode.PERMISSION_DENIED
    recoverable = False


class InsufficientSpaceError(SyncForgeError):
    code = ErrorCode.INSUFFICIENT_SPACE
    recoverable = True


class OperationCancelledError(SyncForgeError):
    code = ErrorCode.OPERATION_CANCELLED
    recoverable = True


class StorageIOError(SyncForgeError):
    code = ErrorCode.IO_ERROR
    recoverable = True


class InvalidOperationError(SyncForgeError):
    code = ErrorCode.INVALID_OPERATION
    recoverable = False


class TaskNotFoundError(InvalidOperationError):
    """No task is registered with this identifier."""


class InvalidTaskTransitionError(InvalidOperationError):
    """The requested change of task state is not allowed."""


class CatalogError(SyncForgeError):
    """The catalog could not be read or written (the change was not applied)."""

    code = ErrorCode.CATALOG_ERROR
    recoverable = False


class UnsupportedCatalogVersionError(CatalogError):
    """The catalog was created by a newer SyncForge; it is never downgraded."""

    code = ErrorCode.CATALOG_VERSION_UNSUPPORTED
