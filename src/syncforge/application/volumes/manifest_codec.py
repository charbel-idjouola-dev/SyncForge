"""Reading and writing the volume manifest ``.syncforge/volume.json``.

The format is public (D08.5): a volume must stay understandable without
SyncForge. The checksum is the SHA-256 of the canonical JSON (UTF-8, sorted
keys, no spaces) of every field except ``checksum`` itself.
"""

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

from syncforge.domain.errors import InvalidEntityStateError
from syncforge.domain.identifiers import VolumeId
from syncforge.domain.paths import RelativePath, make_relative_path
from syncforge.domain.volumes import (
    ManifestCorrupted,
    ManifestMissing,
    ManifestReading,
    ManifestUnsupported,
    ManifestValid,
    SystemHints,
    VolumeManifest,
)

MANIFEST_FORMAT = "syncforge.volume"
MANIFEST_SCHEMA_VERSION = 1
MAX_MANIFEST_BYTES = 64 * 1024

MANIFEST_DIRECTORY: RelativePath = make_relative_path(".syncforge")
MANIFEST_PATH: RelativePath = make_relative_path(".syncforge/volume.json")
MANIFEST_TEMPORARY_PATH: RelativePath = make_relative_path(".syncforge/volume.json.syncforge-part")

_FIELDS = {
    "format",
    "manifest_schema_version",
    "volume_id",
    "created_at",
    "application_version",
    "catalog_id",
    "recorded_hints",
    "checksum",
}
_HINT_FIELDS = {"volume_serial", "file_system", "capacity_bytes"}


def _canonical(document: dict[str, Any]) -> bytes:
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def _checksum(document: dict[str, Any]) -> str:
    body = {key: value for key, value in document.items() if key != "checksum"}
    return "sha256:" + hashlib.sha256(_canonical(body)).hexdigest()


def _format_time(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def encode_manifest(manifest: VolumeManifest) -> bytes:
    """Return the manifest as indented, human-readable UTF-8 JSON."""
    hints = manifest.recorded_hints
    document: dict[str, Any] = {
        "format": MANIFEST_FORMAT,
        "manifest_schema_version": MANIFEST_SCHEMA_VERSION,
        "volume_id": str(manifest.volume_id),
        "created_at": _format_time(manifest.created_at),
        "application_version": manifest.application_version,
        "catalog_id": None if manifest.catalog_id is None else str(manifest.catalog_id),
        "recorded_hints": {
            "volume_serial": hints.volume_serial,
            "file_system": hints.file_system,
            "capacity_bytes": hints.capacity_bytes,
        },
    }
    document["checksum"] = _checksum(document)
    text = json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False)
    return (text + "\n").encode("utf-8")


class _Invalid(Exception):
    pass


def _optional_str(value: object, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or value == "":
        raise _Invalid(f"'{name}' must be a non-empty string or null.")
    return value


def _optional_int(value: object, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise _Invalid(f"'{name}' must be an integer or null.")
    return value


def _uuid(value: object, name: str) -> UUID:
    if not isinstance(value, str):
        raise _Invalid(f"'{name}' must be a UUID string.")
    try:
        return UUID(value)
    except ValueError as error:
        raise _Invalid(f"'{name}' is not a valid UUID.") from error


def _parse(document: dict[str, Any]) -> VolumeManifest:
    if set(document) != _FIELDS:
        raise _Invalid("Unexpected or missing fields.")
    if document["checksum"] != _checksum(document):
        raise _Invalid("Checksum mismatch.")
    raw_hints = document["recorded_hints"]
    if not isinstance(raw_hints, dict) or set(cast(dict[str, Any], raw_hints)) != _HINT_FIELDS:
        raise _Invalid("'recorded_hints' is malformed.")
    hints_doc = cast(dict[str, Any], raw_hints)
    created = document["created_at"]
    if not isinstance(created, str):
        raise _Invalid("'created_at' must be a string.")
    try:
        created_at = datetime.strptime(created, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError as error:
        raise _Invalid("'created_at' is not a UTC date.") from error
    version = document["application_version"]
    if not isinstance(version, str):
        raise _Invalid("'application_version' must be a string.")
    catalog = document["catalog_id"]
    try:
        return VolumeManifest(
            volume_id=VolumeId(_uuid(document["volume_id"], "volume_id")),
            created_at=created_at,
            application_version=version,
            catalog_id=None if catalog is None else _uuid(catalog, "catalog_id"),
            recorded_hints=SystemHints(
                volume_serial=_optional_str(hints_doc["volume_serial"], "volume_serial"),
                file_system=_optional_str(hints_doc["file_system"], "file_system"),
                capacity_bytes=_optional_int(hints_doc["capacity_bytes"], "capacity_bytes"),
            ),
        )
    except InvalidEntityStateError as error:
        raise _Invalid(str(error)) from error


def decode_manifest(data: bytes | None) -> ManifestReading:
    """Interpret the bytes of a manifest file; ``None`` means there is no file.

    Never raises: any problem becomes ``ManifestCorrupted`` with a reason.
    """
    if data is None:
        return ManifestMissing()
    if len(data) > MAX_MANIFEST_BYTES:
        return ManifestCorrupted("The manifest is too large.")
    try:
        raw: object = json.loads(data.decode("utf-8"))
    except UnicodeDecodeError, json.JSONDecodeError:
        return ManifestCorrupted("The manifest is not valid UTF-8 JSON.")
    if not isinstance(raw, dict):
        return ManifestCorrupted("The manifest is not a JSON object.")
    document = cast(dict[str, Any], raw)
    if document.get("format") != MANIFEST_FORMAT:
        return ManifestCorrupted("This is not a SyncForge volume manifest.")
    schema = document.get("manifest_schema_version")
    if isinstance(schema, bool) or not isinstance(schema, int) or schema < 1:
        return ManifestCorrupted("The manifest schema version is invalid.")
    if schema > MANIFEST_SCHEMA_VERSION:
        return ManifestUnsupported(schema)
    try:
        return ManifestValid(_parse(document))
    except _Invalid as error:
        return ManifestCorrupted(str(error))
