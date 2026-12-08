"""Backup engine: protocol, versions folder and every injected failure (D06)."""

import hashlib
import sqlite3
from collections.abc import Iterator
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import BinaryIO

import pytest

from syncforge.application.errors import InvalidOperationError
from syncforge.domain.backups import BackupSet
from syncforge.domain.enums import BackupItemStatus, IdentificationVerdict, OperationStatus
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.paths import RelativePath, make_relative_path
from syncforge.domain.volumes import Identification, ManifestMissing, SystemHints, VolumeObservation
from syncforge.engines import backup as backup_module
from syncforge.engines.backup import PART_SUFFIX, BackupEngine, BackupReport
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import open_catalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter
from syncforge.infrastructure.testing.fake_volume import FakeVolumeAdapter

pytestmark = pytest.mark.integration
S = BackupItemStatus
T0 = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
ROOT_NAME = "SyncForge Backups/Documents"


def p(value: str) -> RelativePath:
    return make_relative_path(value)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


class Cancel:
    def __init__(self, after: int | None) -> None:
        self.left = after

    @property
    def is_cancellation_requested(self) -> bool:
        if self.left is None:
            return False
        self.left -= 1
        return self.left < 0


class Env:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db
        self.clock = Clock()
        self.volume_id = new_volume_id()
        SqliteVolumeRegistry(db).enrol(
            self.volume_id, label="KEY", hints=SystemHints(), mount_point="D:\\", at=T0
        )
        self.catalog = SqliteBackupCatalog(db)
        self.set: BackupSet = self.catalog.create_set(
            "Documents",
            source_root="C:\\Users\\me\\Documents",
            destination_volume_id=self.volume_id,
            destination_root=p(ROOT_NAME),
            at=T0,
        )
        self.source = FakeVolumeAdapter(new_volume_id(), capacity_bytes=10**9)
        self.destination = FakeVolumeAdapter(self.volume_id, capacity_bytes=10**9)
        self.cancel_after: int | None = None
        self.verdict = IdentificationVerdict.RECOGNIZED
        self.identified_as = self.volume_id

    def identification(self) -> Identification:
        observation = VolumeObservation("D:\\", "KEY", SystemHints(), ManifestMissing())
        return Identification(observation, self.verdict, self.identified_as, (), "test")

    def run(self, source: object | None = None, destination: object | None = None) -> BackupReport:
        engine = BackupEngine(
            self.catalog,
            clock=self.clock,
            cancellation=Cancel(self.cancel_after),
            free_space_reserve=0,
        )
        return engine.run(
            self.set,
            source or self.source,  # type: ignore[arg-type]
            destination or self.destination,  # type: ignore[arg-type]
            self.identification(),
        )

    def dest(self, path: str) -> bytes:
        with self.destination.open_read(p(f"{ROOT_NAME}/{path}")) as stream:
            return stream.read()

    def dest_files(self) -> list[str]:
        found: list[str] = []

        def walk(folder: RelativePath) -> None:
            for entry in self.destination.list_directory(folder):
                if entry.kind.value == "directory":
                    walk(entry.path)
                else:
                    found.append(str(entry.path).removeprefix(ROOT_NAME + "/"))

        walk(p(ROOT_NAME))
        return sorted(found)

    def statuses(self, report: BackupReport) -> dict[str, BackupItemStatus]:
        return {str(item.path): item.status for item in report.items}


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    db = open_catalog(tmp_path / "catalog.sqlite3", application_version="0.4.0")
    yield Env(db)
    db.close()


# ----- Normal runs --------------------------------------------------------------------


def test_first_backup_copies_and_verifies_everything(env: Env) -> None:
    env.source.add_file(p("report.pdf"), b"report v1")
    env.source.add_file(p("Photos/beach.jpg"), b"jpeg")
    report = env.run()
    assert report.status is OperationStatus.COMPLETED
    assert env.statuses(report) == {"Photos/beach.jpg": S.COPIED, "report.pdf": S.COPIED}
    assert report.bytes_copied == 13
    assert env.dest_files() == ["Photos/beach.jpg", "report.pdf"]
    assert env.dest("report.pdf") == b"report v1"
    assert env.catalog.operation_status(report.operation_id) is OperationStatus.COMPLETED
    tracked = env.catalog.tracked_files(env.set.id)
    assert tracked[p("report.pdf")].sha256 == sha(b"report v1")
    assert tracked[p("report.pdf")].copy_path == p(f"{ROOT_NAME}/report.pdf")


def test_second_run_copies_nothing(env: Env) -> None:
    env.source.add_file(p("report.pdf"), b"report v1")
    env.run()
    report = env.run()
    assert env.statuses(report) == {"report.pdf": S.UNCHANGED}
    assert report.bytes_copied == 0


def test_modified_file_keeps_the_old_version(env: Env) -> None:
    env.source.add_file(p("Docs/report.pdf"), b"report v1")
    env.run()
    first_backup = env.clock.now
    env.clock.advance(hours=2)
    env.source.add_file(p("Docs/report.pdf"), b"report v2, longer")
    report = env.run()
    assert env.statuses(report) == {"Docs/report.pdf": S.COPIED}
    stamp = first_backup.strftime("%Y%m%d-%H%M%S")
    old_name = f"SyncForge Versions/Docs/report.syncforge-v{stamp}.pdf"
    assert env.dest_files() == ["Docs/report.pdf", old_name]
    assert env.dest("Docs/report.pdf") == b"report v2, longer"
    assert env.dest(old_name) == b"report v1"
    file_id = env.catalog.tracked_files(env.set.id)[p("Docs/report.pdf")].file_id
    assert env.catalog.copies_of(file_id) == (
        (f"{ROOT_NAME}/{old_name}", sha(b"report v1")),
        (f"{ROOT_NAME}/Docs/report.pdf", sha(b"report v2, longer")),
    )


def test_three_versions_in_the_same_second_do_not_collide(env: Env) -> None:
    env.source.add_file(p("a.txt"), b"1")
    env.run()
    env.source.add_file(p("a.txt"), b"22")
    env.run()
    env.source.add_file(p("a.txt"), b"333")
    env.run()
    stamp = T0.strftime("%Y%m%d-%H%M%S")
    assert env.dest_files() == [
        f"SyncForge Versions/a.syncforge-v{stamp}-2.txt",
        f"SyncForge Versions/a.syncforge-v{stamp}.txt",
        "a.txt",
    ]
    assert env.dest(f"SyncForge Versions/a.syncforge-v{stamp}.txt") == b"1"
    assert env.dest(f"SyncForge Versions/a.syncforge-v{stamp}-2.txt") == b"22"


def test_same_content_rewritten_is_not_a_new_version(env: Env) -> None:
    env.source.add_file(p("a.txt"), b"same")
    env.run()
    env.source.add_file(p("a.txt"), b"same")  # new modification time
    report = env.run()
    assert env.statuses(report) == {"a.txt": S.UNCHANGED}
    assert env.dest_files() == ["a.txt"]
    file_id = env.catalog.tracked_files(env.set.id)[p("a.txt")].file_id
    assert len(env.catalog.copies_of(file_id)) == 1
    assert env.statuses(env.run()) == {"a.txt": S.UNCHANGED}


def test_file_deleted_from_source_keeps_its_copy(env: Env) -> None:
    env.source.add_file(p("a.txt"), b"keep me")
    env.run()
    env.source.remove_file(p("a.txt"))
    report = env.run()
    assert env.statuses(report) == {"a.txt": S.KEPT}
    assert report.status is OperationStatus.COMPLETED
    assert env.dest("a.txt") == b"keep me"


def test_copy_deleted_from_destination_is_made_again(env: Env) -> None:
    env.source.add_file(p("a.txt"), b"data")
    env.run()
    env.destination.remove_file(p(f"{ROOT_NAME}/a.txt"))
    assert env.statuses(env.run()) == {"a.txt": S.COPIED}
    assert env.dest("a.txt") == b"data"


def test_unknown_file_at_the_destination_is_never_overwritten(env: Env) -> None:
    env.destination.add_file(p(f"{ROOT_NAME}/a.txt"), b"someone else's file")
    env.destination.add_file(p(f"{ROOT_NAME}/same.txt"), b"identical")
    env.source.add_file(p("a.txt"), b"mine")
    env.source.add_file(p("same.txt"), b"identical")
    report = env.run()
    assert env.statuses(report) == {"a.txt": S.COPIED, "same.txt": S.UNCHANGED}
    stamp = T0.strftime("%Y%m%d-%H%M%S")
    assert env.dest(f"SyncForge Versions/a.syncforge-v{stamp}.txt") == b"someone else's file"
    assert env.dest("a.txt") == b"mine"


# ----- Failures ---------------------------------------------------------------------------


def test_unrecognised_destination_is_refused_before_any_write(env: Env) -> None:
    env.source.add_file(p("a.txt"), b"x")
    env.verdict = IdentificationVerdict.HINTS_MATCH
    with pytest.raises(InvalidOperationError):
        env.run()
    env.verdict = IdentificationVerdict.RECOGNIZED
    env.identified_as = new_volume_id()
    with pytest.raises(InvalidOperationError):
        env.run()
    assert env.destination.list_directory(make_relative_path("x").parent) == ()


def test_write_failure_keeps_old_copy_and_other_files(env: Env) -> None:
    env.source.add_file(p("a.txt"), b"a v1")
    env.source.add_file(p("b.txt"), b"b v1")
    env.run()
    env.source.add_file(p("a.txt"), b"a v2")
    env.source.add_file(p("b.txt"), b"b v2")
    env.destination.fail_next_write()
    report = env.run()
    assert report.status is OperationStatus.PARTIAL
    assert env.statuses(report) == {"a.txt": S.ERROR, "b.txt": S.COPIED}
    assert env.dest("a.txt") == b"a v1"
    assert not any(name.endswith(PART_SUFFIX) for name in env.dest_files())
    assert env.statuses(env.run())["a.txt"] is S.COPIED


def test_corrupted_read_back_is_never_validated(env: Env) -> None:
    env.source.add_file(p("a.txt"), b"a v1")
    env.run()
    env.source.add_file(p("a.txt"), b"a v2")
    env.destination.corrupt_next_read()
    report = env.run()
    (item,) = report.items
    assert item.status is S.ERROR
    assert "differs" in (item.reason or "")
    assert env.dest("a.txt") == b"a v1"
    assert env.dest_files() == ["a.txt"]
    assert env.catalog.tracked_files(env.set.id)[p("a.txt")].sha256 == sha(b"a v1")


class ChangingSource:
    """Changes a file of the source while it is being copied."""

    def __init__(self, inner: FakeVolumeAdapter, victim: RelativePath) -> None:
        self._inner = inner
        self._victim = victim

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)

    def open_read(self, path: RelativePath) -> AbstractContextManager[BinaryIO]:
        reader = self._inner.open_read(path)
        if path == self._victim:
            self._inner.add_file(path, b"changed during the copy")
        return reader


def test_source_changing_during_copy_produces_no_version(env: Env) -> None:
    env.source.add_file(p("live.db"), b"database")
    env.source.add_file(p("calm.txt"), b"calm")
    report = env.run(source=ChangingSource(env.source, p("live.db")))
    assert env.statuses(report) == {"calm.txt": S.COPIED, "live.db": S.UNSTABLE}
    assert report.status is OperationStatus.PARTIAL
    assert env.dest_files() == ["calm.txt"]
    assert p("live.db") not in env.catalog.tracked_files(env.set.id)


def test_full_destination_stops_and_says_so(env: Env) -> None:
    env.destination = FakeVolumeAdapter(env.volume_id, capacity_bytes=10)
    env.source.add_file(p("a.txt"), b"12345")
    env.source.add_file(p("b.txt"), b"1234567890")
    report = env.run()
    assert report.status is OperationStatus.FAILED
    assert "Not enough free space" in (report.note or "")
    assert env.dest_files() == ["a.txt"]


def test_fat32_refuses_files_over_4_gib(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backup_module, "FAT32_MAX_FILE_BYTES", 4)
    env.source.add_file(p("big.iso"), b"12345")
    env.source.add_file(p("ok.txt"), b"1234")
    engine = BackupEngine(
        env.catalog, clock=env.clock, file_system_name="FAT32", free_space_reserve=0
    )
    report = engine.run(env.set, env.source, env.destination, env.identification())
    assert env.statuses(report) == {"big.iso": S.ERROR, "ok.txt": S.COPIED}
    assert "FAT32" in (report.items[0].reason or "")


def test_cancellation_stops_between_files(env: Env) -> None:
    for name in ("a.txt", "b.txt", "c.txt"):
        env.source.add_file(p(name), name.encode())
    env.cancel_after = 1
    report = env.run()
    assert report.status is OperationStatus.CANCELLED
    assert env.dest_files() == ["a.txt"]
    env.cancel_after = None
    assert env.run().status is OperationStatus.COMPLETED
    assert env.dest_files() == ["a.txt", "b.txt", "c.txt"]


def test_leftovers_of_a_crash_are_removed(env: Env) -> None:
    env.destination.add_file(p(f"{ROOT_NAME}/Docs/a.txt{PART_SUFFIX}"), b"half")
    env.source.add_file(p("Docs/a.txt"), b"whole")
    report = env.run()
    assert report.leftovers_removed == 1
    assert env.dest_files() == ["Docs/a.txt"]


def test_a_backup_interrupted_by_a_crash_is_marked_failed(env: Env) -> None:
    stale = env.catalog.begin_operation(env.set, at=T0)
    env.run()
    assert env.catalog.operation_status(stale) is OperationStatus.FAILED


def test_unplugged_destination_fails_cleanly(env: Env) -> None:
    env.source.add_file(p("a.txt"), b"x")
    env.destination.set_available(False)
    report = env.run()
    assert report.status is OperationStatus.FAILED
    assert env.catalog.operation_status(report.operation_id) is OperationStatus.FAILED


# ----- Real files ---------------------------------------------------------------------


def test_real_folders(env: Env, tmp_path: Path) -> None:
    source_root = tmp_path / "Documents"
    (source_root / "Docs").mkdir(parents=True)
    (source_root / "Docs" / "note.txt").write_bytes(b"first")
    key_root = tmp_path / "key"
    key_root.mkdir()
    source = LocalVolumeAdapter(source_root, new_volume_id(), label="source")
    key = LocalVolumeAdapter(key_root, env.volume_id, label="KEY")
    assert env.run(source, key).status is OperationStatus.COMPLETED
    backup = key_root / "SyncForge Backups" / "Documents"
    assert (backup / "Docs" / "note.txt").read_bytes() == b"first"
    env.clock.advance(minutes=5)
    (source_root / "Docs" / "note.txt").write_bytes(b"second, longer")
    assert env.statuses(env.run(source, key)) == {"Docs/note.txt": S.COPIED}
    assert (backup / "Docs" / "note.txt").read_bytes() == b"second, longer"
    versions = list((backup / "SyncForge Versions" / "Docs").iterdir())
    assert [v.read_bytes() for v in versions] == [b"first"]
    assert not list(key_root.rglob(f"*{PART_SUFFIX}"))
