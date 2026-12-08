"""Mirror planner: what a one-way mirror run would do, before doing it (D07.1, D07.2).

The source is compared with the last state the catalog recorded for the mirror:

* **new** and **modified** files are copied (the previous copy goes to the
  versions folder, as in any backup);
* a tracked path missing from the source whose content now appears under exactly
  one new path (and no other) is a **certain move**: it is reproduced by a rename
  on the destination, without copying (D07-b);
* any other tracked path missing from the source is a **deletion to confirm**:
  nothing happens to its copy without a person's yes (D02.1), and then it goes to
  the trash, never deleted (D02-b).

Planning only reads; the engine checks every condition again before acting.
"""

import hashlib
from collections import defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

from syncforge.application.errors import SyncForgeError
from syncforge.application.ports.filesystem import FileSystem
from syncforge.application.volumes.manifest_codec import MANIFEST_DIRECTORY
from syncforge.domain.backups import TrackedFile
from syncforge.domain.entities import FileEntry
from syncforge.domain.enums import FileKind
from syncforge.domain.paths import ROOT, RelativePath

BLOCK_SIZE = 1024 * 1024


@dataclass(slots=True)
class MirrorPlan:
    new: list[RelativePath] = field(default_factory=list[RelativePath])
    modified: list[RelativePath] = field(default_factory=list[RelativePath])
    unchanged: int = 0
    moves: list[tuple[RelativePath, RelativePath]] = field(
        default_factory=list[tuple[RelativePath, RelativePath]]
    )
    deletions: list[RelativePath] = field(default_factory=list[RelativePath])
    unreadable: list[tuple[RelativePath, str]] = field(
        default_factory=list[tuple[RelativePath, str]]
    )

    @property
    def is_empty(self) -> bool:
        return not (self.new or self.modified or self.moves or self.deletions)


def _walk(source: FileSystem, folder: RelativePath, plan: MirrorPlan) -> Iterator[FileEntry]:
    try:
        entries = source.list_directory(folder)
    except SyncForgeError as error:
        if folder == ROOT:
            raise
        plan.unreadable.append((folder, error.message))
        return
    for entry in entries:
        if entry.path == MANIFEST_DIRECTORY:
            continue
        if entry.kind is FileKind.DIRECTORY:
            yield from _walk(source, entry.path, plan)
        else:
            yield entry


def _sha256(source: FileSystem, path: RelativePath) -> str | None:
    digest = hashlib.sha256()
    try:
        with source.open_read(path) as stream:
            while block := stream.read(BLOCK_SIZE):
                digest.update(block)
    except SyncForgeError:
        return None
    return digest.hexdigest()


def plan_mirror(source: FileSystem, tracked: Mapping[RelativePath, TrackedFile]) -> MirrorPlan:
    plan = MirrorPlan()
    seen: dict[RelativePath, FileEntry] = {}
    for entry in _walk(source, ROOT, plan):
        seen[entry.path] = entry
        known = tracked.get(entry.path)
        if known is None:
            plan.new.append(entry.path)
        elif (
            known.source_size_bytes == entry.size_bytes
            and known.source_modified_time_ns == entry.modified_time_ns
            and entry.modified_time_ns is not None
        ):
            plan.unchanged += 1
        else:
            plan.modified.append(entry.path)
    missing = [path for path in tracked if path not in seen]

    missing_by_content: defaultdict[tuple[str, int], list[RelativePath]] = defaultdict(list)
    for path in missing:
        known = tracked[path]
        missing_by_content[(known.sha256, known.source_size_bytes)].append(path)
    sizes = {size for _, size in missing_by_content}
    new_by_content: defaultdict[tuple[str, int], list[RelativePath]] = defaultdict(list)
    for path in plan.new:
        size = seen[path].size_bytes
        if size in sizes and (sha := _sha256(source, path)) is not None:
            new_by_content[(sha, size)].append(path)

    moved_from: set[RelativePath] = set()
    moved_to: set[RelativePath] = set()
    for content, gone in missing_by_content.items():
        arrived = new_by_content.get(content, [])
        if len(gone) == 1 and len(arrived) == 1:
            plan.moves.append((gone[0], arrived[0]))
            moved_from.add(gone[0])
            moved_to.add(arrived[0])
    plan.new = sorted((p for p in plan.new if p not in moved_to), key=str)
    plan.modified.sort(key=str)
    plan.moves.sort(key=lambda move: str(move[1]))
    plan.deletions = sorted((p for p in missing if p not in moved_from), key=str)
    return plan
