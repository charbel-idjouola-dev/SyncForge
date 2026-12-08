"""A ``VolumeAdapter`` working on real files under a root folder.

Used for any mounted volume (a drive root such as ``E:\\``) and, in tests, for a
temporary folder. It follows the same contract as the fake volume:

* parents are never created implicitly;
* a write goes to a temporary file in the same folder, is flushed to disk, then
  renamed over the target only when the ``with`` block ends normally: an
  interrupted write leaves the previous content untouched;
* symbolic links and junctions are never followed and never listed.

Technical exceptions are translated into ``SyncForgeError`` subclasses, keeping
the original exception as the cause.
"""

import errno
import os
import shutil
import uuid
from collections.abc import Generator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import BinaryIO, NoReturn

from syncforge.application.errors import (
    EntryAlreadyExistsError,
    EntryNotFoundError,
    InsufficientSpaceError,
    InvalidOperationError,
    PermissionDeniedError,
    ReadOnlyVolumeError,
    StorageIOError,
    SyncForgeError,
    VolumeUnavailableError,
)
from syncforge.domain.entities import FileEntry, Volume
from syncforge.domain.enums import FileKind, VolumeState
from syncforge.domain.identifiers import VolumeId
from syncforge.domain.paths import ROOT, RelativePath, make_relative_path, parent_of

TEMPORARY_SUFFIX = ".syncforge-tmp"


def translate_os_error(error: OSError, what: str) -> NoReturn:
    """Raise the ``SyncForgeError`` matching ``error``."""
    translated: SyncForgeError
    match error:
        case FileNotFoundError():
            translated = EntryNotFoundError(f"Not found: {what}.")
        case FileExistsError():
            translated = EntryAlreadyExistsError(f"Already exists: {what}.")
        case NotADirectoryError() | IsADirectoryError():
            translated = InvalidOperationError(f"Wrong kind of entry: {what}.")
        case PermissionError():
            translated = PermissionDeniedError(f"Permission denied: {what}.")
        case _ if error.errno == errno.ENOSPC:
            translated = InsufficientSpaceError(f"Not enough space: {what}.")
        case _ if error.errno == errno.EROFS:
            translated = ReadOnlyVolumeError(f"Read-only volume: {what}.")
        case _ if error.errno == errno.EINVAL:
            translated = InvalidOperationError(f"Invalid name or operation: {what}.")
        case _:
            translated = StorageIOError(f"Input/output error on {what}: {error}.")
    raise translated from error


class LocalVolumeAdapter:
    def __init__(self, root: Path, volume_id: VolumeId, *, label: str) -> None:
        self._root = root
        self._volume_id = volume_id
        self._label = label

    @property
    def root(self) -> Path:
        return self._root

    # ----- Volume description ---------------------------------------------------

    @property
    def volume(self) -> Volume:
        state = VolumeState.ONLINE if self.is_available() else VolumeState.OFFLINE
        return Volume(id=self._volume_id, label=self._label, state=state)

    @property
    def free_bytes(self) -> int:
        self._check_available()
        try:
            return shutil.disk_usage(self._root).free
        except OSError as error:
            translate_os_error(error, str(self._root))

    def is_available(self) -> bool:
        return self._root.is_dir()

    # ----- FileSystem contract ---------------------------------------------------

    def stat(self, path: RelativePath) -> FileEntry:
        self._check_available()
        real = self._real(path)
        try:
            info = real.lstat()
        except OSError as error:
            translate_os_error(error, str(path))
        if real.is_symlink() or real.is_junction():
            raise InvalidOperationError(f"{path} is a link; links are not followed.")
        if real.is_dir():
            return FileEntry(path, FileKind.DIRECTORY, 0, None)
        return FileEntry(path, FileKind.FILE, info.st_size, info.st_mtime_ns)

    def list_directory(self, path: RelativePath) -> tuple[FileEntry, ...]:
        self._check_available()
        self._require_directory(path)
        try:
            with os.scandir(self._real(path)) as entries:
                names = sorted(
                    entry.name
                    for entry in entries
                    if not (entry.is_symlink() or entry.is_junction())
                )
        except OSError as error:
            translate_os_error(error, str(path))
        prefix = "" if path == ROOT else f"{path}/"
        return tuple(self.stat(make_relative_path(prefix + name)) for name in names)

    def open_read(self, path: RelativePath) -> AbstractContextManager[BinaryIO]:
        self._check_available()
        self._require_file(path)
        return self._reader(path)

    def open_write(self, path: RelativePath) -> AbstractContextManager[BinaryIO]:
        self._check_available()
        self._require_directory(parent_of(path))
        if self._kind(path) is FileKind.DIRECTORY:
            raise InvalidOperationError(f"{path} is a directory, not a file.")
        return self._writer(path)

    def create_directory(self, path: RelativePath) -> None:
        self._check_available()
        if path == ROOT or self._kind(path) is not None:
            raise EntryAlreadyExistsError(f"Something already exists at {path}.")
        self._require_directory(parent_of(path))
        try:
            self._real(path).mkdir()
        except OSError as error:
            translate_os_error(error, str(path))

    def replace(self, source: RelativePath, destination: RelativePath) -> None:
        self._check_available()
        self._require_file(source)
        self._require_directory(parent_of(destination))
        if self._kind(destination) is FileKind.DIRECTORY:
            raise InvalidOperationError(f"Cannot replace the directory {destination}.")
        if source == destination:
            return
        try:
            os.replace(self._real(source), self._real(destination))
        except OSError as error:
            translate_os_error(error, f"{source} -> {destination}")

    def remove_file(self, path: RelativePath) -> None:
        self._check_available()
        self._require_file(path)
        try:
            self._real(path).unlink()
        except OSError as error:
            translate_os_error(error, str(path))

    # ----- Internals --------------------------------------------------------------

    def _real(self, path: RelativePath) -> Path:
        return self._root.joinpath(*path.parts)

    def _kind(self, path: RelativePath) -> FileKind | None:
        try:
            return self.stat(path).kind
        except EntryNotFoundError:
            return None

    def _require_directory(self, path: RelativePath) -> None:
        if path == ROOT:
            return
        kind = self._kind(path)
        if kind is None:
            raise EntryNotFoundError(f"Directory not found: {path}.")
        if kind is not FileKind.DIRECTORY:
            raise InvalidOperationError(f"{path} is a file, not a directory.")

    def _require_file(self, path: RelativePath) -> None:
        kind = self._kind(path)
        if kind is None:
            raise EntryNotFoundError(f"File not found: {path}.")
        if kind is not FileKind.FILE:
            raise InvalidOperationError(f"{path} is a directory, not a file.")

    def _check_available(self) -> None:
        if not self.is_available():
            raise VolumeUnavailableError(f"Volume {self._label!r} is not connected.")

    @contextmanager
    def _reader(self, path: RelativePath) -> Generator[BinaryIO]:
        try:
            stream = self._real(path).open("rb")
        except OSError as error:
            translate_os_error(error, str(path))
        with stream:
            yield stream

    @contextmanager
    def _writer(self, path: RelativePath) -> Generator[BinaryIO]:
        target = self._real(path)
        temporary = target.with_name(f"{target.name}.{uuid.uuid4().hex}{TEMPORARY_SUFFIX}")
        try:
            stream = temporary.open("xb")
        except OSError as error:
            translate_os_error(error, str(path))
        try:
            with stream:
                yield stream
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        except OSError as error:
            temporary.unlink(missing_ok=True)
            translate_os_error(error, str(path))
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
