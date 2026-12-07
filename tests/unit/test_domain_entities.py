"""Entities are immutable and refuse inconsistent data."""

import dataclasses

import pytest

from syncforge.domain.entities import FileEntry, FileVersion, Volume
from syncforge.domain.enums import FileKind, TaskState, VolumeState
from syncforge.domain.errors import InvalidEntityStateError
from syncforge.domain.identifiers import new_file_id, new_file_version_id, new_volume_id
from syncforge.domain.paths import make_relative_path


def test_entities_are_immutable() -> None:
    volume = Volume(id=new_volume_id(), label="Backup 4 TB", state=VolumeState.ONLINE)
    with pytest.raises(dataclasses.FrozenInstanceError):
        volume.label = "Other"  # type: ignore[misc]


def test_file_version_refuses_negative_size() -> None:
    with pytest.raises(InvalidEntityStateError):
        FileVersion(
            id=new_file_version_id(), file_id=new_file_id(), size_bytes=-1, modified_time_ns=None
        )


def test_directory_entry_has_zero_size() -> None:
    path = make_relative_path("Documents")
    with pytest.raises(InvalidEntityStateError):
        FileEntry(path=path, kind=FileKind.DIRECTORY, size_bytes=10, modified_time_ns=None)


def test_volume_states_follow_the_specification() -> None:
    assert {state.value for state in VolumeState} == {
        "online",
        "offline",
        "identification_pending",
        "identity_ambiguous",
        "degraded",
        "read_only",
        "replaced",
        "retired",
    }


def test_terminal_task_states() -> None:
    terminal = {state for state in TaskState if state.is_terminal}
    assert terminal == {TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED}
