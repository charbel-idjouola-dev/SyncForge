"""What the Supports page says about a drive (UI-08, UI-09)."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from syncforge.application.drives import (
    CHECK_CHOICES,
    NAME_MAX,
    Connection,
    DriveRecord,
    FolderOnDrive,
    describe_drive,
    drive_name,
)
from syncforge.domain.enums import SetPolicy, SpaceLevel
from syncforge.domain.identifiers import FileId, FileVersionId, StoredCopyId, new_volume_id
from syncforge.domain.paths import make_relative_path
from syncforge.domain.retention import StoredVersion
from syncforge.domain.volumes import FAT32_MAX_FILE_BYTES

VOLUME = new_volume_id()
pytestmark = pytest.mark.unit
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
GB = 10**9
DOCS = FolderOnDrive("Docs", SetPolicy.VERSIONED, make_relative_path("SyncForge Backups/Docs"))
WORK = FolderOnDrive("Work sync", SetPolicy.TWO_WAY, make_relative_path("SyncForge Sync/Work"))


def record(**changes: object) -> DriveRecord:
    values: dict[str, object] = {
        "volume_id": VOLUME,
        "label": "KEY",
        "connection": Connection.RECOGNISED,
        "mount_point": "D:\\",
        "file_system": "NTFS",
        "capacity_bytes": 4 * GB,
        "free_bytes": 3 * GB,
        "enrolled_at": NOW - timedelta(days=30),
        "last_seen_at": NOW,
        "last_check": None,
        "check_every": None,
        "problems": (),
    }
    values.update(changes)
    return DriveRecord(**values)  # type: ignore[arg-type]


def copy(
    path: str,
    size: int,
    *,
    age: timedelta = timedelta(0),
    current: bool = True,
    protected: bool = False,
    file: FileId | None = None,
) -> StoredVersion:
    return StoredVersion(
        StoredCopyId(uuid4()),
        file or FileId(uuid4()),
        FileVersionId(uuid4()),
        make_relative_path(path),
        size,
        "0" * 64,
        NOW - age,
        current,
        protected,
    )


def test_contents_per_folder_and_old_versions() -> None:
    report = FileId(uuid4())
    versions = [
        copy("SyncForge Backups/Docs/a.txt", 10),
        copy("SyncForge Backups/Docs/sub/b.txt", 20),
        copy("SyncForge Backups/Docs/report.pdf", 100, file=report),
        copy("SyncForge Versions/Docs/report.v1.pdf", 90, current=False, file=report),
        copy("SyncForge Sync/Work/notes.txt", 5),
        copy("SyncForge Backups/Docs-old/x.txt", 7),  # another folder that merely starts alike
    ]
    detail = describe_drive(record(), [WORK, DOCS], versions, now=NOW)
    assert [(c.folder.name, c.files, c.bytes) for c in detail.contents] == [
        ("Docs", 3, 130),
        ("Work sync", 1, 5),
    ]
    assert (detail.old_versions, detail.old_bytes) == (1, 90)
    assert detail.cleanup_copies == 0  # a recent old version is kept by the rules


def test_cleanup_follows_the_retention_rules() -> None:
    file = FileId(uuid4())
    versions = [
        copy("SyncForge Backups/Docs/a.txt", 10, file=file),
        copy("v/a.1", 30, age=timedelta(days=400), current=False, file=file),
        copy("v/a.2", 40, age=timedelta(days=401), current=False, file=file, protected=True),
        copy("v/a.3", 50, age=timedelta(days=2), current=False, file=file),
    ]
    detail = describe_drive(record(), [DOCS], versions, now=NOW)
    assert (detail.cleanup_copies, detail.cleanup_bytes) == (1, 30)
    assert detail.protected_versions == 1
    assert detail.old_versions == 3


def test_space_only_when_connected() -> None:
    connected = describe_drive(record(free_bytes=GB // 2), [], [], now=NOW)
    assert connected.space is SpaceLevel.WARNING
    assert connected.used_bytes == 4 * GB - GB // 2
    away = describe_drive(
        record(connection=Connection.AWAY, mount_point=None, free_bytes=None), [], [], now=NOW
    )
    assert away.space is None and away.used_bytes is None


def test_fat32_limits_the_file_size() -> None:
    assert describe_drive(record(file_system="FAT32"), [], [], now=NOW).max_file_bytes == (
        FAT32_MAX_FILE_BYTES
    )
    assert describe_drive(record(file_system="exFAT"), [], [], now=NOW).max_file_bytes is None
    assert describe_drive(record(file_system=None), [], [], now=NOW).max_file_bytes is None


def test_the_current_version_counts_in_the_rules() -> None:
    """An older version of the same day as the current one may go (D03-a)."""
    file = FileId(uuid4())
    versions = [
        copy("SyncForge Backups/Docs/a.txt", 10, age=timedelta(days=10), file=file),
        copy("v/a.1", 30, age=timedelta(days=10, hours=1), current=False, file=file),
    ]
    detail = describe_drive(record(), [DOCS], versions, now=NOW)
    assert (detail.cleanup_copies, detail.cleanup_bytes) == (1, 30)


# ----- Actions on a drive (09 j) ------------------------------------------------------


def test_a_drive_name_is_tidied_and_checked() -> None:
    assert drive_name("  Clé   bleue ", ["AUTRE"]) == "Clé bleue"
    assert drive_name("x" * NAME_MAX, []) == "x" * NAME_MAX
    for text, others, reason in (
        ("", [], "vide"),
        ("\t \n", [], "vide"),
        ("x" * (NAME_MAX + 1), [], "40 caractères"),
        ("clé​", [], "invisible"),
        ("autre", ["AUTRE"], "s'appelle déjà « autre »"),
    ):
        with pytest.raises(ValueError, match=reason):
            drive_name(text, others)


def test_check_choices_default_to_a_week_and_include_never() -> None:
    assert [p for _, p in CHECK_CHOICES] == [
        timedelta(days=1),
        timedelta(days=7),
        timedelta(days=30),
        None,
    ]
