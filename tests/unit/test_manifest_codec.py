"""Volume manifest: round trip and every way a manifest can be unreadable."""

import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest

from syncforge.application.volumes.manifest_codec import (
    MANIFEST_SCHEMA_VERSION,
    MAX_MANIFEST_BYTES,
    decode_manifest,
    encode_manifest,
)
from syncforge.domain.errors import InvalidEntityStateError
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.volumes import (
    ManifestCorrupted,
    ManifestMissing,
    ManifestUnsupported,
    ManifestValid,
    SystemHints,
    VolumeManifest,
)


def make_manifest(**changes: Any) -> VolumeManifest:
    values: dict[str, Any] = {
        "volume_id": new_volume_id(),
        "created_at": datetime(2026, 12, 8, 14, 0, tzinfo=UTC),
        "application_version": "0.2.0",
        "catalog_id": None,
        "recorded_hints": SystemHints("1A2B-3C4D", "exFAT", 31_457_280_000),
    }
    values.update(changes)
    return VolumeManifest(**values)


def document_of(manifest: VolumeManifest) -> dict[str, Any]:
    return json.loads(encode_manifest(manifest))


def bytes_of(document: dict[str, Any]) -> bytes:
    return json.dumps(document).encode("utf-8")


def test_round_trip() -> None:
    manifest = make_manifest(catalog_id=uuid4())
    assert decode_manifest(encode_manifest(manifest)) == ManifestValid(manifest)


def test_round_trip_with_unknown_hints() -> None:
    manifest = make_manifest(recorded_hints=SystemHints())
    assert decode_manifest(encode_manifest(manifest)) == ManifestValid(manifest)


def test_encoding_is_readable_and_stable() -> None:
    manifest = make_manifest()
    data = encode_manifest(manifest)
    assert data == encode_manifest(manifest)
    text = data.decode("utf-8")
    assert '"format": "syncforge.volume"' in text
    assert text.endswith("\n")
    assert document_of(manifest)["checksum"].startswith("sha256:")


def test_dates_are_stored_in_utc() -> None:
    benin = timezone(timedelta(hours=1))
    manifest = make_manifest(created_at=datetime(2026, 12, 8, 15, 0, tzinfo=benin))
    assert document_of(manifest)["created_at"] == "2026-12-08T14:00:00Z"


def test_missing_file() -> None:
    assert decode_manifest(None) == ManifestMissing()


def test_newer_schema_is_unsupported_not_corrupted() -> None:
    document = document_of(make_manifest())
    document["manifest_schema_version"] = MANIFEST_SCHEMA_VERSION + 1
    assert decode_manifest(bytes_of(document)) == ManifestUnsupported(MANIFEST_SCHEMA_VERSION + 1)


def tampered_volume_id(document: dict[str, Any]) -> None:
    document["volume_id"] = str(uuid4())


def removed_field(document: dict[str, Any]) -> None:
    del document["created_at"]


def extra_field(document: dict[str, Any]) -> None:
    document["owner"] = "someone"


def wrong_format(document: dict[str, Any]) -> None:
    document["format"] = "other.tool"


def bad_schema(document: dict[str, Any]) -> None:
    document["manifest_schema_version"] = "1"


def zero_schema(document: dict[str, Any]) -> None:
    document["manifest_schema_version"] = 0


def bad_hints(document: dict[str, Any]) -> None:
    document["recorded_hints"] = ["1A2B-3C4D"]


@pytest.mark.parametrize(
    "damage",
    [
        tampered_volume_id,
        removed_field,
        extra_field,
        wrong_format,
        bad_schema,
        zero_schema,
        bad_hints,
    ],
)
def test_damaged_documents_are_corrupted(damage: Any) -> None:
    document = document_of(make_manifest())
    damage(document)
    assert isinstance(decode_manifest(bytes_of(document)), ManifestCorrupted)


def resigned(document: dict[str, Any]) -> bytes:
    """Recompute a correct checksum so only the field validation can refuse it."""
    body = {key: value for key, value in document.items() if key != "checksum"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    document["checksum"] = "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return bytes_of(document)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("volume_id", "not-a-uuid"),
        ("volume_id", 42),
        ("catalog_id", "not-a-uuid"),
        ("created_at", "08/12/2026"),
        ("created_at", 1765202400),
        ("application_version", ""),
        ("application_version", 2),
    ],
)
def test_invalid_values_with_valid_checksum_are_corrupted(field: str, value: object) -> None:
    document = document_of(make_manifest())
    document[field] = value
    assert isinstance(decode_manifest(resigned(document)), ManifestCorrupted)


@pytest.mark.parametrize(
    ("hint", "value"),
    [("volume_serial", ""), ("capacity_bytes", -1), ("capacity_bytes", True), ("file_system", 3)],
)
def test_invalid_hints_with_valid_checksum_are_corrupted(hint: str, value: object) -> None:
    document = document_of(make_manifest())
    document["recorded_hints"][hint] = value
    assert isinstance(decode_manifest(resigned(document)), ManifestCorrupted)


@pytest.mark.parametrize(
    "data",
    [b"", b"\xff\xfe", b"not json", b"[1, 2]", b'"text"', b" " * (MAX_MANIFEST_BYTES + 1)],
)
def test_unreadable_bytes_are_corrupted(data: bytes) -> None:
    assert isinstance(decode_manifest(data), ManifestCorrupted)


def test_manifest_requires_a_time_zone() -> None:
    with pytest.raises(InvalidEntityStateError):
        make_manifest(created_at=datetime(2026, 12, 8, 14, 0))
