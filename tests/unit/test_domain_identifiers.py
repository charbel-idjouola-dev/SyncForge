"""Identifiers are UUIDs, freshly generated and never reused."""

from uuid import UUID

from syncforge.domain.identifiers import new_file_id, new_task_id, new_volume_id


def test_identifiers_are_uuids() -> None:
    assert isinstance(new_file_id(), UUID)
    assert isinstance(new_volume_id(), UUID)


def test_identifiers_are_unique() -> None:
    assert len({new_task_id() for _ in range(1000)}) == 1000
