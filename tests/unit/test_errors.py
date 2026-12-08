"""Every failure carries a stable code and keeps its technical cause."""

import pytest

from syncforge.application.errors import (
    CatalogError,
    EntryNotFoundError,
    ErrorCode,
    InsufficientSpaceError,
    InvalidOperationError,
    InvalidTaskTransitionError,
    OperationCancelledError,
    PermissionDeniedError,
    ReadOnlyVolumeError,
    StorageIOError,
    SyncForgeError,
    UnsupportedCatalogVersionError,
    VolumeUnavailableError,
)


@pytest.mark.parametrize(
    ("error_type", "code", "recoverable"),
    [
        (VolumeUnavailableError, ErrorCode.VOLUME_UNAVAILABLE, True),
        (ReadOnlyVolumeError, ErrorCode.VOLUME_READ_ONLY, False),
        (EntryNotFoundError, ErrorCode.ENTRY_NOT_FOUND, False),
        (PermissionDeniedError, ErrorCode.PERMISSION_DENIED, False),
        (InsufficientSpaceError, ErrorCode.INSUFFICIENT_SPACE, True),
        (OperationCancelledError, ErrorCode.OPERATION_CANCELLED, True),
        (StorageIOError, ErrorCode.IO_ERROR, True),
        (InvalidOperationError, ErrorCode.INVALID_OPERATION, False),
        (CatalogError, ErrorCode.CATALOG_ERROR, False),
        (UnsupportedCatalogVersionError, ErrorCode.CATALOG_VERSION_UNSUPPORTED, False),
    ],
)
def test_error_codes(error_type: type[SyncForgeError], code: ErrorCode, recoverable: bool) -> None:
    error = error_type("message")
    assert error.code is code
    assert error.recoverable is recoverable
    assert error.message == "message"


def test_task_errors_are_invalid_operations() -> None:
    assert issubclass(InvalidTaskTransitionError, InvalidOperationError)


def test_technical_cause_is_kept() -> None:
    original = PermissionError("Access is denied")
    with pytest.raises(PermissionDeniedError) as caught:
        try:
            raise original
        except PermissionError as exc:
            raise PermissionDeniedError("Cannot read the file.") from exc
    assert caught.value.__cause__ is original
