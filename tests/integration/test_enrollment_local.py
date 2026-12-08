"""End to end on real files: enrol a folder, then identify it, then damage it."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from syncforge.application.volumes.enrollment import enroll_volume, read_manifest
from syncforge.domain.enums import IdentificationVerdict
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.volumes import KnownVolume, SystemHints, VolumeObservation
from syncforge.engines.volume_identity import identify_volumes
from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter

pytestmark = pytest.mark.integration
HINTS = SystemHints("1A2B-3C4D", "exFAT", 31_457_280_000)


def observe(volume: LocalVolumeAdapter, hints: SystemHints = HINTS) -> VolumeObservation:
    return VolumeObservation(str(volume.root), "KEY", hints, read_manifest(volume))


def test_enrol_identify_and_detect_damage(tmp_path: Path) -> None:
    volume = LocalVolumeAdapter(tmp_path, new_volume_id(), label="KEY")
    manifest = enroll_volume(
        volume, HINTS, now=lambda: datetime(2026, 12, 8, tzinfo=UTC), application_version="0.2.0"
    )
    catalog = [KnownVolume(manifest.volume_id, "KEY", HINTS)]
    manifest_file = tmp_path / ".syncforge" / "volume.json"
    assert manifest_file.is_file()
    assert sorted(p.name for p in (tmp_path / ".syncforge").iterdir()) == [
        "README.txt",
        "volume.json",
    ]

    (result,) = identify_volumes([observe(volume)], catalog)
    assert result.verdict is IdentificationVerdict.RECOGNIZED

    manifest_file.write_bytes(manifest_file.read_bytes().replace(b"exFAT", b"NTFS"))
    (result,) = identify_volumes([observe(volume)], catalog)
    assert result.verdict is IdentificationVerdict.CORRUPTED
    assert not result.writes_allowed

    manifest_file.unlink()
    (result,) = identify_volumes([observe(volume)], catalog)
    assert result.verdict is IdentificationVerdict.HINTS_MATCH
