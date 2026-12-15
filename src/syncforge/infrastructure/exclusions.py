"""A folder of the computer seen without its excluded files (milestone 09 i)."""

from collections.abc import Mapping, Sequence
from pathlib import Path

from syncforge.application.exclusions import is_excluded_by
from syncforge.domain.entities import FileEntry
from syncforge.domain.identifiers import VolumeId
from syncforge.domain.paths import RelativePath
from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter


class ExcludingFolder(LocalVolumeAdapter):
    """Listing never shows an excluded file or folder, so no engine sees it."""

    def __init__(
        self, root: Path, volume_id: VolumeId, *, label: str, rules: Sequence[str] = ()
    ) -> None:
        super().__init__(root, volume_id, label=label)
        self._rules = tuple(rules)

    def list_directory(self, path: RelativePath) -> tuple[FileEntry, ...]:
        entries = super().list_directory(path)
        if not self._rules:
            return entries
        return tuple(e for e in entries if not is_excluded_by(self._rules, e.path))


def without_excluded[T](
    tracked: Mapping[RelativePath, T], rules: Sequence[str]
) -> dict[RelativePath, T]:
    """Files known from earlier runs, minus the excluded ones: their copies are never
    taken for files deleted from the computer."""
    return {path: item for path, item in tracked.items() if not is_excluded_by(rules, path)}
