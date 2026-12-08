"""Identification rules: one test per row of docs/milestones/02-volume-identity.md."""

from datetime import UTC, datetime

from syncforge.domain.enums import Confidence, IdentificationVerdict, VolumeState
from syncforge.domain.identifiers import VolumeId, new_volume_id
from syncforge.domain.volumes import (
    KnownVolume,
    ManifestCorrupted,
    ManifestMissing,
    ManifestReading,
    ManifestUnsupported,
    ManifestValid,
    SystemHints,
    VolumeManifest,
    VolumeObservation,
)
from syncforge.engines.volume_identity import (
    Identification,
    hints_conflict,
    hints_match,
    identify_volumes,
)

V = IdentificationVerdict
KEY_HINTS = SystemHints("1A2B-3C4D", "exFAT", 31_457_280_000)


def valid(volume_id: VolumeId, hints: SystemHints = KEY_HINTS) -> ManifestValid:
    return ManifestValid(
        VolumeManifest(
            volume_id=volume_id,
            created_at=datetime(2026, 12, 8, tzinfo=UTC),
            application_version="0.2.0",
            catalog_id=None,
            recorded_hints=hints,
        )
    )


def seen(
    manifest: ManifestReading, hints: SystemHints = KEY_HINTS, mount: str = "E:\\"
) -> VolumeObservation:
    return VolumeObservation(mount_point=mount, label="KEY", hints=hints, manifest=manifest)


def known(volume_id: VolumeId, hints: SystemHints = KEY_HINTS) -> KnownVolume:
    return KnownVolume(volume_id=volume_id, label="KEY", recorded_hints=hints)


def one(observation: VolumeObservation, *catalog: KnownVolume) -> Identification:
    (result,) = identify_volumes([observation], catalog)
    return result


def assert_blocked(result: Identification) -> None:
    assert not result.writes_allowed
    assert result.confidence is not Confidence.HIGH


def test_recognized_volume_may_be_written() -> None:
    volume_id = new_volume_id()
    result = one(seen(valid(volume_id)), known(volume_id))
    assert result.verdict is V.RECOGNIZED
    assert result.volume_id == volume_id
    assert (result.confidence, result.state) == (Confidence.HIGH, VolumeState.ONLINE)
    assert result.writes_allowed


def test_new_letter_and_label_do_not_change_identity() -> None:
    volume_id = new_volume_id()
    observation = VolumeObservation("F:\\", "RENAMED", KEY_HINTS, valid(volume_id))
    assert one(observation, known(volume_id)).verdict is V.RECOGNIZED


def test_file_system_name_case_is_ignored() -> None:
    volume_id = new_volume_id()
    hints = SystemHints("1a2b-3c4d", "EXFAT", 31_457_280_000)
    assert one(seen(valid(volume_id), hints), known(volume_id)).verdict is V.RECOGNIZED


def test_unknown_observed_hints_do_not_block() -> None:
    volume_id = new_volume_id()
    assert one(seen(valid(volume_id), SystemHints()), known(volume_id)).verdict is V.RECOGNIZED


def test_changed_hints_need_confirmation() -> None:
    volume_id = new_volume_id()
    hints = SystemHints("9999-0000", "NTFS", 31_457_280_000)
    result = one(seen(valid(volume_id), hints), known(volume_id))
    assert result.verdict is V.HINTS_CHANGED
    assert result.candidates == (volume_id,)
    assert "volume serial" in result.reason and "file system" in result.reason
    assert result.state is VolumeState.IDENTIFICATION_PENDING
    assert_blocked(result)


def test_clone_blocks_both_volumes() -> None:
    volume_id = new_volume_id()
    results = identify_volumes(
        [seen(valid(volume_id), mount="E:\\"), seen(valid(volume_id), mount="F:\\")],
        [known(volume_id)],
    )
    assert [r.verdict for r in results] == [V.DUPLICATE, V.DUPLICATE]
    for result in results:
        assert result.state is VolumeState.IDENTITY_AMBIGUOUS
        assert result.confidence is Confidence.LOW
        assert_blocked(result)


def test_clone_does_not_affect_other_volumes() -> None:
    cloned, other = new_volume_id(), new_volume_id()
    other_hints = SystemHints("5555-6666", "NTFS", 1_000)
    results = identify_volumes(
        [seen(valid(cloned)), seen(valid(cloned)), seen(valid(other, other_hints), other_hints)],
        [known(cloned), known(other, other_hints)],
    )
    assert [r.verdict for r in results] == [V.DUPLICATE, V.DUPLICATE, V.RECOGNIZED]


def test_manifest_unknown_to_catalog() -> None:
    volume_id = new_volume_id()
    result = one(seen(valid(volume_id)))
    assert result.verdict is V.UNKNOWN_MANIFEST
    assert result.volume_id == volume_id
    assert result.confidence is Confidence.MEDIUM
    assert_blocked(result)


def test_corrupted_manifest() -> None:
    result = one(seen(ManifestCorrupted("Checksum mismatch.")), known(new_volume_id()))
    assert result.verdict is V.CORRUPTED
    assert "Checksum mismatch." in result.reason
    assert result.state is VolumeState.IDENTITY_AMBIGUOUS
    assert_blocked(result)


def test_newer_manifest_is_read_only() -> None:
    result = one(seen(ManifestUnsupported(2)))
    assert result.verdict is V.UNSUPPORTED
    assert result.state is VolumeState.READ_ONLY
    assert_blocked(result)


def test_missing_manifest_matching_one_known_volume() -> None:
    volume_id = new_volume_id()
    result = one(seen(ManifestMissing()), known(volume_id), known(new_volume_id(), SystemHints()))
    assert result.verdict is V.HINTS_MATCH
    assert result.volume_id is None
    assert result.candidates == (volume_id,)
    assert result.confidence is Confidence.MEDIUM
    assert_blocked(result)


def test_missing_manifest_matching_several_known_volumes() -> None:
    first, second = new_volume_id(), new_volume_id()
    result = one(seen(ManifestMissing()), known(first), known(second))
    assert result.verdict is V.AMBIGUOUS
    assert set(result.candidates) == {first, second}
    assert result.state is VolumeState.IDENTITY_AMBIGUOUS
    assert_blocked(result)


def test_new_volume() -> None:
    other = SystemHints("5555-6666", "NTFS", 1_000)
    result = one(seen(ManifestMissing()), known(new_volume_id(), other))
    assert result.verdict is V.NEW_VOLUME
    assert (result.volume_id, result.candidates) == (None, ())
    assert result.state is VolumeState.IDENTIFICATION_PENDING
    assert_blocked(result)


def test_without_serial_a_missing_manifest_never_matches() -> None:
    no_serial = SystemHints(None, "exFAT", 31_457_280_000)
    assert not hints_match(no_serial, KEY_HINTS)
    assert not hints_match(KEY_HINTS, no_serial)
    assert one(seen(ManifestMissing(), no_serial), known(new_volume_id())).verdict is V.NEW_VOLUME


def test_reformatted_volume_is_new() -> None:
    """A reformat erases the manifest and changes the serial: never matched silently."""
    reformatted = SystemHints("7777-8888", "exFAT", 31_457_280_000)
    assert one(seen(ManifestMissing(), reformatted), known(new_volume_id())).verdict is V.NEW_VOLUME


def test_hints_conflict_lists_every_difference() -> None:
    assert hints_conflict(KEY_HINTS, KEY_HINTS) == ()
    assert hints_conflict(KEY_HINTS, SystemHints("X", "NTFS", 1)) == (
        "volume serial",
        "file system",
        "capacity",
    )


def test_results_keep_input_order() -> None:
    first, second = new_volume_id(), new_volume_id()
    hints = SystemHints("5555-6666", "NTFS", 1_000)
    results = identify_volumes(
        [seen(valid(second, hints), hints, "F:\\"), seen(valid(first), mount="E:\\")],
        [known(first), known(second, hints)],
    )
    assert [r.observation.mount_point for r in results] == ["F:\\", "E:\\"]
