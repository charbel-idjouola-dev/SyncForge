"""In-memory fake volume, used to test SyncForge without touching any real disk.

It stores everything in Python dictionaries and never calls ``open``, ``os`` or
``shutil``. It can simulate the failures of a real drive:

* unplugged (``set_available(False)``),
* write-protected (``set_read_only(True)``),
* full (``capacity_bytes``),
* the next read or write fails (``fail_next_read`` / ``fail_next_write``),
* the next read returns damaged data (``corrupt_next_read``).

Golden rule: an operation that is refused or interrupted never leaves a partial
change. Writes go to a buffer and are committed only when the ``with`` block
ends normally. This is stricter than real file systems on purpose and must not
be read as a guarantee already provided by NTFS, exFAT or APFS.
"""

import io
from collections.abc import Generator
from contextlib import AbstractContextManager, contextmanager
from typing import BinaryIO

from syncforge.application.errors import (
    EntryAlreadyExistsError,
    EntryNotFoundError,
    InsufficientSpaceError,
    InvalidOperationError,
    ReadOnlyVolumeError,
    StorageIOError,
    VolumeUnavailableError,
)
from syncforge.domain.entities import FileEntry, Volume
from syncforge.domain.enums import FileKind, VolumeState
from syncforge.domain.identifiers import VolumeId
from syncforge.domain.paths import ROOT, RelativePath, parent_of


class FakeVolumeAdapter:
    def __init__(
        self,
        volume_id: VolumeId,
        *,
        label: str = "Fake volume",
        capacity_bytes: int = 10_000_000,
    ) -> None:
        if capacity_bytes < 0:
            raise ValueError("Capacity cannot be negative.")
        self._volume_id = volume_id
        self._label = label
        self._capacity_bytes = capacity_bytes
        self._files: dict[RelativePath, bytes] = {}
        self._mtimes: dict[RelativePath, int] = {}
        self._directories: set[RelativePath] = set()
        self._tick = 0
        self._available = True
        self._read_only = False
        self._fail_next_read = False
        self._fail_next_write = False
        self._corrupt_next_read = False

    # ----- Volume description ---------------------------------------------------

    @property
    def volume(self) -> Volume:
        if not self._available:
            state = VolumeState.OFFLINE
        elif self._read_only:
            state = VolumeState.READ_ONLY
        else:
            state = VolumeState.ONLINE
        return Volume(id=self._volume_id, label=self._label, state=state)

    @property
    def capacity_bytes(self) -> int:
        return self._capacity_bytes

    @property
    def used_bytes(self) -> int:
        return sum(len(content) for content in self._files.values())

    @property
    def free_bytes(self) -> int:
        return self._capacity_bytes - self.used_bytes

    def is_available(self) -> bool:
        return self._available

    # ----- Failure controls (tests only) ---------------------------------------

    def set_available(self, available: bool) -> None:
        self._available = available

    def set_read_only(self, read_only: bool) -> None:
        self._read_only = read_only

    def fail_next_read(self) -> None:
        self._fail_next_read = True

    def fail_next_write(self) -> None:
        self._fail_next_write = True

    def corrupt_next_read(self) -> None:
        self._corrupt_next_read = True

    # ----- Test setup helpers (bypass failures, not part of VolumeAdapter) -------

    def add_directory(self, path: RelativePath) -> None:
        """Create a directory and its missing parents, for test setup."""
        if path == ROOT:
            return
        if path in self._files:
            raise InvalidOperationError(f"A file already exists at {path}.")
        self.add_directory(parent_of(path))
        self._directories.add(path)

    def add_file(self, path: RelativePath, content: bytes) -> None:
        """Insert a file and its missing parent directories, for test setup."""
        if path in self._directories:
            raise InvalidOperationError(f"A directory already exists at {path}.")
        self.add_directory(parent_of(path))
        self._files[path] = bytes(content)
        self._mtimes[path] = self._next_tick()

    # ----- FileSystem contract ---------------------------------------------------

    def stat(self, path: RelativePath) -> FileEntry:
        self._check_available()
        if self._is_directory(path):
            return FileEntry(
                path=path, kind=FileKind.DIRECTORY, size_bytes=0, modified_time_ns=None
            )
        if path in self._files:
            return FileEntry(
                path=path,
                kind=FileKind.FILE,
                size_bytes=len(self._files[path]),
                modified_time_ns=self._mtimes[path],
            )
        raise EntryNotFoundError(f"No file or directory at {path}.")

    def list_directory(self, path: RelativePath) -> tuple[FileEntry, ...]:
        self._check_available()
        self._require_directory(path)
        children = [p for p in (*self._directories, *self._files) if parent_of(p) == path]
        return tuple(self.stat(child) for child in sorted(children, key=str))

    def open_read(self, path: RelativePath) -> AbstractContextManager[BinaryIO]:
        self._check_available()
        content = self._require_file(path)
        if self._fail_next_read:
            self._fail_next_read = False
            raise StorageIOError(f"Simulated read failure on {path}.")
        if self._corrupt_next_read:
            self._corrupt_next_read = False
            if content:
                content = bytes([content[0] ^ 0xFF]) + content[1:]
        return self._reader(content)

    def open_write(self, path: RelativePath) -> AbstractContextManager[BinaryIO]:
        self._check_writable()
        self._require_directory(parent_of(path))
        if self._is_directory(path):
            raise InvalidOperationError(f"{path} is a directory, not a file.")
        return self._writer(path)

    def create_directory(self, path: RelativePath) -> None:
        self._check_writable()
        if path == ROOT or path in self._directories or path in self._files:
            raise EntryAlreadyExistsError(f"Something already exists at {path}.")
        self._require_directory(parent_of(path))
        self._directories.add(path)

    def replace(self, source: RelativePath, destination: RelativePath) -> None:
        self._check_writable()
        content = self._require_file(source)
        self._require_directory(parent_of(destination))
        if self._is_directory(destination):
            raise InvalidOperationError(f"Cannot replace the directory {destination}.")
        if source == destination:
            return
        self._files[destination] = content
        self._mtimes[destination] = self._mtimes[source]
        del self._files[source]
        del self._mtimes[source]

    def remove_file(self, path: RelativePath) -> None:
        self._check_writable()
        if self._is_directory(path):
            raise InvalidOperationError(f"{path} is a directory; remove_file only removes files.")
        self._require_file(path)
        del self._files[path]
        del self._mtimes[path]

    # ----- Internals --------------------------------------------------------------

    @contextmanager
    def _reader(self, content: bytes) -> Generator[BinaryIO]:
        with io.BytesIO(content) as stream:
            yield stream

    @contextmanager
    def _writer(self, path: RelativePath) -> Generator[BinaryIO]:
        buffer = io.BytesIO()
        yield buffer  # an exception inside the ``with`` block skips the commit
        self._commit(path, buffer.getvalue())

    def _commit(self, path: RelativePath, data: bytes) -> None:
        # Every check happens before the first change: a refusal changes nothing.
        self._check_writable()
        self._require_directory(parent_of(path))
        if self._fail_next_write:
            self._fail_next_write = False
            raise StorageIOError(f"Simulated write failure on {path}.")
        current_size = len(self._files.get(path, b""))
        if self.used_bytes - current_size + len(data) > self._capacity_bytes:
            raise InsufficientSpaceError(
                f"Not enough space to write {len(data)} bytes to {path} "
                f"({self.free_bytes + current_size} bytes available)."
            )
        self._files[path] = data
        self._mtimes[path] = self._next_tick()

    def _next_tick(self) -> int:
        self._tick += 1
        return self._tick

    def _is_directory(self, path: RelativePath) -> bool:
        return path == ROOT or path in self._directories

    def _require_directory(self, path: RelativePath) -> None:
        if self._is_directory(path):
            return
        if path in self._files:
            raise InvalidOperationError(f"{path} is a file, not a directory.")
        raise EntryNotFoundError(f"Directory not found: {path}.")

    def _require_file(self, path: RelativePath) -> bytes:
        if path in self._files:
            return self._files[path]
        if self._is_directory(path):
            raise InvalidOperationError(f"{path} is a directory, not a file.")
        raise EntryNotFoundError(f"File not found: {path}.")

    def _check_available(self) -> None:
        if not self._available:
            raise VolumeUnavailableError(f"Volume {self._label!r} is not connected.")

    def _check_writable(self) -> None:
        self._check_available()
        if self._read_only:
            raise ReadOnlyVolumeError(f"Volume {self._label!r} is read-only.")
