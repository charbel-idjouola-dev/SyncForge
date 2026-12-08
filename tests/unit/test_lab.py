"""Volume lab commands, with a fake probe pointing at temporary folders."""

import io
from datetime import UTC, datetime
from pathlib import Path

import pytest

from syncforge.application.ports.volumes import DriveType, ProbedVolume
from syncforge.domain.volumes import SystemHints
from syncforge.interfaces.cli.lab import command_enroll, command_list, load_catalog

HINTS = SystemHints("1A2B-3C4D", "exFAT", 31_457_280_000)


class FakeProbe:
    def __init__(self, *volumes: ProbedVolume) -> None:
        self.volumes = volumes

    def list_volumes(self) -> tuple[ProbedVolume, ...]:
        return self.volumes


def drive(
    root: Path, kind: DriveType = DriveType.REMOVABLE, read_only: bool = False
) -> ProbedVolume:
    root.mkdir(exist_ok=True)
    return ProbedVolume(str(root), "KEY", kind, read_only, HINTS)


def run_list(probe: FakeProbe, catalog: Path) -> str:
    out = io.StringIO()
    assert command_list(probe, catalog, out) == 0
    return out.getvalue()


def run_enroll(
    probe: FakeProbe, catalog: Path, target: str, answer: str = "YES"
) -> tuple[int, str]:
    out = io.StringIO()
    code = command_enroll(
        probe,
        catalog,
        target,
        confirm=lambda _: answer,
        out=out,
        now=lambda: datetime(2026, 12, 8, tzinfo=UTC),
    )
    return code, out.getvalue()


@pytest.fixture
def catalog(tmp_path: Path) -> Path:
    return tmp_path / "lab" / "known.json"


def test_enrol_then_recognize_after_letter_change(tmp_path: Path, catalog: Path) -> None:
    key = drive(tmp_path / "E")
    assert "new_volume" in run_list(FakeProbe(key), catalog)

    code, text = run_enroll(FakeProbe(key), catalog, str(key.mount_point))
    assert code == 0, text
    assert len(load_catalog(catalog)) == 1

    moved = ProbedVolume(key.mount_point, "RENAMED", DriveType.REMOVABLE, False, HINTS)
    text = run_list(FakeProbe(moved), catalog)
    assert "verdict: recognized" in text
    assert "writes allowed: yes" in text


def test_enrol_requires_typed_confirmation(tmp_path: Path, catalog: Path) -> None:
    key = drive(tmp_path / "E")
    code, text = run_enroll(FakeProbe(key), catalog, key.mount_point, answer="yes")
    assert code == 1
    assert "Nothing was written" in text
    assert not (tmp_path / "E" / ".syncforge").exists()
    assert not catalog.exists()


def test_fixed_and_read_only_drives_are_refused(tmp_path: Path, catalog: Path) -> None:
    fixed = drive(tmp_path / "C", DriveType.FIXED)
    assert run_enroll(FakeProbe(fixed), catalog, fixed.mount_point)[0] == 2
    locked = drive(tmp_path / "F", read_only=True)
    assert run_enroll(FakeProbe(locked), catalog, locked.mount_point)[0] == 2
    assert run_enroll(FakeProbe(), catalog, "Z:")[0] == 2


def test_second_enrolment_is_refused(tmp_path: Path, catalog: Path) -> None:
    key = drive(tmp_path / "E")
    assert run_enroll(FakeProbe(key), catalog, key.mount_point)[0] == 0
    code, text = run_enroll(FakeProbe(key), catalog, key.mount_point)
    assert code == 1
    assert "already has" in text
    assert len(load_catalog(catalog)) == 1


def test_damaged_manifest_blocks_writes(tmp_path: Path, catalog: Path) -> None:
    key = drive(tmp_path / "E")
    run_enroll(FakeProbe(key), catalog, key.mount_point)
    manifest = tmp_path / "E" / ".syncforge" / "volume.json"
    manifest.write_text("{}", encoding="utf-8")
    text = run_list(FakeProbe(key), catalog)
    assert "verdict: corrupted" in text
    assert "writes allowed: no" in text
