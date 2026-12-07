"""Contracts for reading and writing a storage volume.

These are low-level primitives, not a backup or synchronization policy. Each
adapter (in-memory fake now, Windows / macOS later) states its own physical
guarantees; a successful call never proves that data is durably protected:
integrity checking is a separate responsibility.
"""

from contextlib import AbstractContextManager
from typing import BinaryIO, Protocol

from syncforge.domain.entities import FileEntry, Volume
from syncforge.domain.paths import RelativePath


class FileSystem(Protocol):
    def stat(self, path: RelativePath) -> FileEntry:
        """Describe a file or directory. ``ROOT`` describes the volume root."""
        ...

    def list_directory(self, path: RelativePath) -> tuple[FileEntry, ...]:
        """List the direct children of a directory, sorted by path."""
        ...

    def open_read(self, path: RelativePath) -> AbstractContextManager[BinaryIO]:
        """Open an existing file for binary reading."""
        ...

    def open_write(self, path: RelativePath) -> AbstractContextManager[BinaryIO]:
        """Create or overwrite a file. The parent directory must already exist."""
        ...

    def create_directory(self, path: RelativePath) -> None:
        """Create one directory. The parent must exist; parents are never created."""
        ...

    def replace(self, source: RelativePath, destination: RelativePath) -> None:
        """Move a file onto ``destination``, replacing an existing file there."""
        ...

    def remove_file(self, path: RelativePath) -> None:
        """Delete one file. Dangerous: never called directly from a user interface."""
        ...


class VolumeAdapter(FileSystem, Protocol):
    """A file system plus what SyncForge needs to know about the volume itself."""

    @property
    def volume(self) -> Volume: ...

    @property
    def free_bytes(self) -> int: ...

    def is_available(self) -> bool: ...
