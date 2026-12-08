"""Scanner on the in-memory volume with a real SQLite catalog."""

import hashlib
import sqlite3
from collections.abc import Iterator
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

import pytest

from syncforge.application.errors import VolumeUnavailableError
from syncforge.application.volumes.manifest_codec import MANIFEST_PATH
from syncforge.domain.enums import HashSource, ScanStatus, ScanVerdict
from syncforge.domain.identifiers import ScanId, VolumeId, new_volume_id
from syncforge.domain.paths import ROOT, RelativePath, make_relative_path
from syncforge.domain.scans import FileObservation
from syncforge.domain.volumes import SystemHints
from syncforge.engines.scanner import Scanner, ScanReport
from syncforge.infrastructure.catalog.database import open_catalog
from syncforge.infrastructure.catalog.scans import SqliteScanCatalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.testing.fake_volume import FakeVolumeAdapter

pytestmark = pytest.mark.integration
V = ScanVerdict
NOW = datetime(2026, 12, 8, tzinfo=UTC)


def p(value: str) -> RelativePath:
    return make_relative_path(value)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Fixture:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db
        self.volume_id: VolumeId = new_volume_id()
        SqliteVolumeRegistry(db).enrol(
            self.volume_id, label="KEY", hints=SystemHints(), mount_point="D:\\", at=NOW
        )
        self.fs = FakeVolumeAdapter(self.volume_id)
        self.catalog = SqliteScanCatalog(db)
        self.cancel_after: int | None = None

    def scan(self, fs: object | None = None) -> tuple[ScanReport, dict[str, FileObservation]]:
        token = _Token(self.cancel_after)
        scanner = Scanner(
            fs or self.fs,  # type: ignore[arg-type]
            self.catalog,
            clock=lambda: NOW,
            cancellation=token,
        )
        report = scanner.scan(self.volume_id)
        observations = {str(o.path): o for o in self.catalog.observations(report.scan_id)}
        return report, observations


class _Token:
    def __init__(self, cancel_after: int | None) -> None:
        self._left = cancel_after

    @property
    def is_cancellation_requested(self) -> bool:
        if self._left is None:
            return False
        self._left -= 1
        return self._left < 0


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Fixture]:
    db = open_catalog(tmp_path / "catalog.sqlite3", application_version="0.3.0")
    yield Fixture(db)
    db.close()


def verdicts(observations: dict[str, FileObservation]) -> dict[str, ScanVerdict]:
    return {path: o.verdict for path, o in observations.items()}


def test_first_scan_finds_new_files_and_skips_syncforge_folder(env: Fixture) -> None:
    env.fs.add_file(p("a.txt"), b"alpha")
    env.fs.add_file(p("Docs/b.txt"), b"beta")
    env.fs.add_file(MANIFEST_PATH, b"{}")
    report, seen = env.scan()
    assert report.status is ScanStatus.COMPLETED
    assert verdicts(seen) == {"Docs/b.txt": V.NEW, "a.txt": V.NEW}
    assert seen["a.txt"].sha256 == sha(b"alpha")
    assert seen["a.txt"].hash_source is HashSource.COMPUTED
    assert seen["a.txt"].file_id is not None and seen["a.txt"].version_id is not None
    assert report.bytes_hashed == 9
    assert env.catalog.scan_status(report.scan_id) is ScanStatus.COMPLETED


def test_unchanged_files_reuse_their_hash(env: Fixture) -> None:
    env.fs.add_file(p("a.txt"), b"alpha")
    _, first = env.scan()
    report, second = env.scan()
    assert verdicts(second) == {"a.txt": V.UNCHANGED}
    assert second["a.txt"].hash_source is HashSource.REUSED
    assert (second["a.txt"].file_id, second["a.txt"].version_id) == (
        first["a.txt"].file_id,
        first["a.txt"].version_id,
    )
    assert (report.bytes_hashed, report.hashes_reused) == (0, 1)


def test_modified_file_gets_a_new_version_of_the_same_file(env: Fixture) -> None:
    env.fs.add_file(p("a.txt"), b"alpha")
    _, first = env.scan()
    env.fs.add_file(p("a.txt"), b"ALPHA, changed")
    _, second = env.scan()
    a = second["a.txt"]
    assert a.verdict is V.MODIFIED
    assert a.file_id == first["a.txt"].file_id
    assert a.version_id != first["a.txt"].version_id
    assert a.file_id is not None
    assert env.catalog.versions_of(a.file_id) == (sha(b"alpha"), sha(b"ALPHA, changed"))


def test_rewritten_with_same_content_is_unchanged(env: Fixture) -> None:
    env.fs.add_file(p("a.txt"), b"alpha")
    _, first = env.scan()
    env.fs.add_file(p("a.txt"), b"alpha")  # new modification time, same bytes
    _, second = env.scan()
    assert second["a.txt"].verdict is V.UNCHANGED
    assert second["a.txt"].hash_source is HashSource.COMPUTED
    assert second["a.txt"].version_id == first["a.txt"].version_id


def test_missing_is_reported_kept_and_never_deleted(env: Fixture) -> None:
    env.fs.add_file(p("a.txt"), b"alpha")
    env.fs.add_file(p("keep.txt"), b"keep")
    _, first = env.scan()
    env.fs.remove_file(p("a.txt"))
    _, second = env.scan()
    assert verdicts(second) == {"a.txt": V.MISSING, "keep.txt": V.UNCHANGED}
    assert second["a.txt"].file_id == first["a.txt"].file_id
    _, third = env.scan()
    assert third["a.txt"].verdict is V.MISSING
    env.fs.add_file(p("a.txt"), b"alpha")
    _, fourth = env.scan()
    assert fourth["a.txt"].verdict is V.UNCHANGED
    assert fourth["a.txt"].file_id == first["a.txt"].file_id


def test_unique_move_keeps_the_identity(env: Fixture) -> None:
    env.fs.add_file(p("Old/report.pdf"), b"report")
    _, first = env.scan()
    env.fs.replace(p("Old/report.pdf"), p("report.pdf"))
    _, second = env.scan()
    assert verdicts(second) == {"report.pdf": V.MOVED}
    moved = second["report.pdf"]
    assert moved.moved_from == p("Old/report.pdf")
    assert moved.file_id == first["Old/report.pdf"].file_id
    assert moved.version_id == first["Old/report.pdf"].version_id


def test_ambiguous_move_keeps_paths_separate(env: Fixture) -> None:
    env.fs.add_file(p("one.txt"), b"same")
    env.fs.add_file(p("two.txt"), b"same")
    _, first = env.scan()
    assert first["one.txt"].file_id != first["two.txt"].file_id  # same content, two files
    env.fs.remove_file(p("one.txt"))
    env.fs.remove_file(p("two.txt"))
    env.fs.add_file(p("three.txt"), b"same")
    _, second = env.scan()
    assert verdicts(second) == {"one.txt": V.MISSING, "three.txt": V.NEW, "two.txt": V.MISSING}
    assert second["three.txt"].file_id not in {first["one.txt"].file_id, first["two.txt"].file_id}


class ChangingVolume:
    """Delegates to a fake volume but changes a file while it is being read."""

    def __init__(self, inner: FakeVolumeAdapter, victim: RelativePath) -> None:
        self._inner = inner
        self._victim = victim

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)

    def open_read(self, path: RelativePath) -> AbstractContextManager[BinaryIO]:
        reader = self._inner.open_read(path)
        if path == self._victim:
            self._inner.add_file(path, b"changed meanwhile")
        return reader


def test_file_changing_during_hashing_is_unreadable(env: Fixture) -> None:
    env.fs.add_file(p("live.log"), b"line 1")
    report, seen = env.scan(ChangingVolume(env.fs, p("live.log")))
    assert seen["live.log"].verdict is V.UNREADABLE
    assert seen["live.log"].sha256 is None
    assert "changed while" in (seen["live.log"].note or "")
    assert report.bytes_hashed == 0


def test_read_failure_is_unreadable_not_missing(env: Fixture) -> None:
    env.fs.add_file(p("a.txt"), b"alpha")
    env.fs.fail_next_read()
    _, seen = env.scan()
    assert seen["a.txt"].verdict is V.UNREADABLE
    assert seen["a.txt"].file_id is None


def test_interrupted_scan_creates_nothing_and_is_not_a_reference(env: Fixture) -> None:
    for name in ("a.txt", "b.txt", "c.txt"):
        env.fs.add_file(p(name), name.encode())
    env.cancel_after = 1
    report, seen = env.scan()
    assert report.status is ScanStatus.INTERRUPTED
    assert len(seen) == 1
    assert all(o.file_id is None for o in seen.values())
    env.cancel_after = None
    _, complete = env.scan()
    assert set(verdicts(complete).values()) == {V.NEW}
    assert len(complete) == 3


def test_unplugged_volume_fails_the_scan(env: Fixture) -> None:
    env.fs.set_available(False)
    with pytest.raises(VolumeUnavailableError):
        env.scan()
    statuses = env.db.execute("SELECT status FROM scans").fetchall()
    assert statuses == [("failed",)]


def test_stale_running_scan_becomes_interrupted(env: Fixture) -> None:
    stale: ScanId = env.catalog.begin_scan(env.volume_id, ROOT, at=NOW)
    env.scan()
    assert env.catalog.scan_status(stale) is ScanStatus.INTERRUPTED


def test_unchanged_large_tree_hashes_nothing_the_second_time(env: Fixture) -> None:
    for index in range(200):
        env.fs.add_file(p(f"Photos/{index:03}.jpg"), bytes([index % 256]) * 1000)
    first, _ = env.scan()
    second, _ = env.scan()
    assert first.bytes_hashed == 200_000
    assert (second.bytes_hashed, second.hashes_reused) == (0, 200)
    assert second.counts[V.UNCHANGED] == 200


def test_real_folder(env: Fixture, tmp_path: Path) -> None:
    from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter

    root = tmp_path / "key"
    (root / "Docs").mkdir(parents=True)
    (root / "Docs" / "note.txt").write_bytes(b"first")
    volume = LocalVolumeAdapter(root, env.volume_id, label="KEY")
    _, first = env.scan(volume)
    assert verdicts(first) == {"Docs/note.txt": V.NEW}
    report, second = env.scan(volume)
    assert second["Docs/note.txt"].verdict is V.UNCHANGED
    assert report.hashes_reused == 1
    (root / "Docs" / "note.txt").write_bytes(b"second, longer")
    _, third = env.scan(volume)
    assert third["Docs/note.txt"].verdict is V.MODIFIED


def test_system_folders_at_the_root_are_skipped(env: Fixture) -> None:
    env.fs.add_file(p("System Volume Information/IndexerVolumeGuid"), b"x")
    env.fs.add_file(p("$RECYCLE.BIN/S-1-5-21/desktop.ini"), b"x")
    env.fs.add_file(p("Docs/System Volume Information/mine.txt"), b"kept: not at the root")
    env.fs.add_file(p("photo.png"), b"png")
    _, seen = env.scan()
    assert set(seen) == {"Docs/System Volume Information/mine.txt", "photo.png"}


def test_files_seen_before_an_exclusion_are_not_reported_missing(env: Fixture) -> None:
    from syncforge.domain.identifiers import new_file_id, new_file_version_id
    from syncforge.domain.scans import NewVersion

    file_id, version_id = new_file_id(), new_file_version_id()
    scan_id = env.catalog.begin_scan(env.volume_id, ROOT, at=NOW)
    old = FileObservation(
        p("System Volume Information/WPSettings.dat"),
        V.NEW,
        1,
        1,
        sha(b"x"),
        HashSource.COMPUTED,
        file_id,
        version_id,
    )
    env.catalog.finish_scan(
        scan_id,
        status=ScanStatus.COMPLETED,
        observations=[old],
        new_versions=[NewVersion(version_id, file_id, 1, 1, sha(b"x"), new_file=True)],
        at=NOW,
    )
    env.fs.add_file(p("photo.png"), b"png")
    _, seen = env.scan()
    assert set(seen) == {"photo.png"}
