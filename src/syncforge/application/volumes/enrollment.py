"""Reading the manifest of a volume and preparing (enrolling) a new volume.

Enrolment writes ``.syncforge/volume.json`` on a volume that has none. It never
overwrites an existing manifest, even a damaged one: repairing an identity is a
human decision (D05.8). The manifest is written to a temporary file, renamed,
then read back and checked.
"""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from syncforge.application.errors import (
    EntryAlreadyExistsError,
    EntryNotFoundError,
    InvalidOperationError,
    StorageIOError,
)
from syncforge.application.ports.filesystem import FileSystem
from syncforge.application.volumes.manifest_codec import (
    MANIFEST_DIRECTORY,
    MANIFEST_PATH,
    MANIFEST_TEMPORARY_PATH,
    MAX_MANIFEST_BYTES,
    decode_manifest,
    encode_manifest,
)
from syncforge.domain.enums import FileKind
from syncforge.domain.identifiers import VolumeId, new_volume_id
from syncforge.domain.paths import make_relative_path
from syncforge.domain.volumes import (
    ManifestCorrupted,
    ManifestMissing,
    ManifestReading,
    ManifestValid,
    SystemHints,
    VolumeManifest,
)

README_PATH = make_relative_path(".syncforge/README.txt")
README_TEXT = (
    "This folder belongs to SyncForge (https://github.com/charbel-idjouola-dev/SyncForge).\n"
    "It identifies this drive. Do not delete or edit it: SyncForge would stop\n"
    "writing to this drive until you confirm its identity.\n"
    "Your own files on this drive stay readable without SyncForge.\n"
)


def read_manifest(fs: FileSystem) -> ManifestReading:
    """Read and interpret ``.syncforge/volume.json``; never raises for bad content."""
    try:
        folder = fs.stat(MANIFEST_DIRECTORY)
    except EntryNotFoundError:
        return ManifestMissing()
    if folder.kind is not FileKind.DIRECTORY:
        return ManifestCorrupted("'.syncforge' is not a folder.")
    try:
        entry = fs.stat(MANIFEST_PATH)
    except EntryNotFoundError:
        return ManifestMissing()
    if entry.kind is not FileKind.FILE:
        return ManifestCorrupted("'volume.json' is not a file.")
    with fs.open_read(MANIFEST_PATH) as stream:
        data = stream.read(MAX_MANIFEST_BYTES + 1)
    return decode_manifest(data)


def enroll_volume(
    fs: FileSystem,
    hints: SystemHints,
    *,
    now: Callable[[], datetime],
    application_version: str,
    catalog_id: UUID | None = None,
    volume_id: VolumeId | None = None,
) -> VolumeManifest:
    """Give a new identity to a volume that has no manifest.

    Raises ``EntryAlreadyExistsError`` if any manifest (valid or not) is present.
    """
    if not isinstance(read_manifest(fs), ManifestMissing):
        raise EntryAlreadyExistsError("This volume already has a SyncForge manifest.")
    manifest = VolumeManifest(
        volume_id=volume_id if volume_id is not None else new_volume_id(),
        created_at=now(),
        application_version=application_version,
        catalog_id=catalog_id,
        recorded_hints=hints,
    )
    try:
        kind = fs.stat(MANIFEST_DIRECTORY).kind
    except EntryNotFoundError:
        fs.create_directory(MANIFEST_DIRECTORY)
        kind = FileKind.DIRECTORY
    if kind is not FileKind.DIRECTORY:
        raise InvalidOperationError("'.syncforge' exists but is not a folder.")
    try:
        fs.stat(README_PATH)
    except EntryNotFoundError:
        with fs.open_write(README_PATH) as stream:
            stream.write(README_TEXT.encode("utf-8"))
    with fs.open_write(MANIFEST_TEMPORARY_PATH) as stream:
        stream.write(encode_manifest(manifest))
    fs.replace(MANIFEST_TEMPORARY_PATH, MANIFEST_PATH)
    stored = read_manifest(fs)
    # Equality is checked on the stored form: dates are kept to the second.
    expected = decode_manifest(encode_manifest(manifest))
    if stored != expected or not isinstance(stored, ManifestValid):
        raise StorageIOError("The manifest read back differs from the one written.")
    return stored.manifest
