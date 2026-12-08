"""Recovery files written on every backup drive (D08.5).

``.syncforge/recovery/`` holds a README, a JSON manifest of every copy on the
drive and a stand-alone tool, so that the drive can be recovered without
SyncForge and without its catalog.
"""

import json
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from syncforge.application.errors import EntryNotFoundError
from syncforge.application.ports.filesystem import FileSystem
from syncforge.application.volumes.manifest_codec import MANIFEST_DIRECTORY
from syncforge.domain.identifiers import VolumeId
from syncforge.domain.paths import RelativePath, make_relative_path
from syncforge.domain.recovery import RecoveryCopy, RecoverySet

RECOVERY_DIRECTORY = make_relative_path(f"{MANIFEST_DIRECTORY}/recovery")
RECOVERY_MANIFEST = make_relative_path(f"{RECOVERY_DIRECTORY}/recovery-manifest.json")
RECOVERY_README = make_relative_path(f"{RECOVERY_DIRECTORY}/README.txt")
RECOVERY_TOOL = make_relative_path(f"{RECOVERY_DIRECTORY}/recover.py")
FORMAT = "syncforge-recovery"
FORMAT_VERSION = 2

README_TEXT = """SyncForge - recovering this drive without SyncForge
=====================================================

Your files are ordinary files. You can copy them back with any file explorer:

  SyncForge Backups\\<name>\\...    latest version of each file, original name
  SyncForge Mirrors\\<name>\\...    a mirror of a folder
  ...\\SyncForge Versions\\...       older versions: name.syncforge-vYYYYMMDD-HHMMSS.ext
  ...\\SyncForge Trash\\...          files deleted from a mirrored folder:
                                    name.syncforge-dYYYYMMDD-HHMMSS.ext
  (times are UTC)

recovery-manifest.json lists every copy with its SHA-256 fingerprint, size and
date, and the original name of every older version.

With Python 3 installed (https://www.python.org), the tool next to this file
checks and extracts without SyncForge and without its catalog. Open a terminal
in this folder, then:

  python recover.py list
  python recover.py verify
  python recover.py extract "<name>" "C:\\Recovered"
  python recover.py extract "<name>" "C:\\Recovered" --at 2026-12-31 --with-deleted

The tool never writes on this drive and never overwrites a file.
"""


def _copy(copy: RecoveryCopy, stamp: Callable[[datetime], str]) -> dict[str, object]:
    entry: dict[str, object] = {
        "copy": str(copy.copy_path),
        "sha256": copy.sha256,
        "size": copy.size_bytes,
        "at": stamp(copy.at),
        "kind": str(copy.kind),
    }
    if copy.modified_time_ns is not None:
        entry["mtime_ns"] = copy.modified_time_ns
    return entry


def encode_recovery_manifest(
    *,
    volume_id: VolumeId,
    generated_at: datetime,
    application_version: str,
    sets: Sequence[RecoverySet],
) -> bytes:
    def stamp(moment: datetime) -> str:
        return moment.astimezone(UTC).isoformat()

    document = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "volume_id": str(volume_id),
        "generated_at": stamp(generated_at),
        "application_version": application_version,
        "sets": [
            {
                "name": s.name,
                "policy": str(s.policy),
                "source_root": s.source_root,
                "destination_root": str(s.destination_root),
                "files": [
                    {
                        "path": str(f.path),
                        "present": f.present,
                        "copies": [_copy(c, stamp) for c in f.copies],
                    }
                    for f in s.files
                ],
            }
            for s in sets
        ],
    }
    return json.dumps(document, ensure_ascii=False, indent=1).encode("utf-8")


def _write_atomically(fs: FileSystem, path: RelativePath, content: bytes) -> None:
    temporary = make_relative_path(f"{path}.syncforge-tmp")
    with fs.open_write(temporary) as stream:
        stream.write(content)
    fs.replace(temporary, path)


def write_recovery_files(fs: FileSystem, *, manifest: bytes, tool_source: str) -> None:
    """Refresh the three recovery files; each one is replaced only once fully written."""
    for folder in (MANIFEST_DIRECTORY, RECOVERY_DIRECTORY):
        try:
            fs.stat(folder)
        except EntryNotFoundError:
            fs.create_directory(folder)
    _write_atomically(fs, RECOVERY_README, README_TEXT.replace("\n", "\r\n").encode("utf-8"))
    _write_atomically(fs, RECOVERY_TOOL, tool_source.encode("utf-8"))
    _write_atomically(fs, RECOVERY_MANIFEST, manifest)
