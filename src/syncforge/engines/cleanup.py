"""Clean-up engine: delete the copies of a confirmed plan, checking everything again (D03-b).

The plan comes from ``plan_cleanup``; a person confirmed it. For each copy the
engine checks, at the moment of deleting:

* the volume is recognised with high confidence and is the planned one;
* the copy is still prunable under the rules (it may have been protected since);
* the path is inside a ``SyncForge Versions`` folder;
* the file is there with the expected size and SHA-256 (never a file we do not know).

Anything doubtful is skipped and reported, never deleted.
"""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from syncforge.application.errors import EntryNotFoundError, InvalidOperationError, SyncForgeError
from syncforge.application.ports.filesystem import FileSystem
from syncforge.application.ports.retention import RetentionCatalog
from syncforge.domain.identifiers import VolumeId
from syncforge.domain.retention import (
    DEFAULT_POLICY,
    CleanupPlan,
    RetentionPolicy,
    StoredVersion,
    judge,
)
from syncforge.domain.volumes import Identification
from syncforge.engines.backup import BLOCK_SIZE, VERSIONS_FOLDER


@dataclass(slots=True)
class CleanupReport:
    deleted: list[StoredVersion] = field(default_factory=list[StoredVersion])
    skipped: list[tuple[StoredVersion, str]] = field(
        default_factory=list[tuple[StoredVersion, str]]
    )
    unrecorded: list[tuple[StoredVersion, str]] = field(
        default_factory=list[tuple[StoredVersion, str]]
    )
    """Deleted from the drive, but the catalog could not record it (reported, never hidden)."""

    @property
    def freed_bytes(self) -> int:
        return sum(copy.size_bytes for copy in self.deleted)


class CleanupEngine:
    def __init__(
        self,
        catalog: RetentionCatalog,
        *,
        clock: Callable[[], datetime],
        policy: RetentionPolicy = DEFAULT_POLICY,
    ) -> None:
        self._catalog = catalog
        self._clock = clock
        self._policy = policy

    def execute(
        self,
        plan: CleanupPlan,
        volume_id: VolumeId,
        fs: FileSystem,
        identification: Identification,
        *,
        now: datetime,
    ) -> CleanupReport:
        """Delete the planned copies; ``now`` is the moment the rules are judged at."""
        if not identification.writes_allowed or identification.volume_id != volume_id:
            raise InvalidOperationError(
                "The drive is not the recognised volume of this plan: nothing was deleted."
            )
        report = CleanupReport()
        for planned in plan.copies:
            reason = self._refusal(planned, volume_id, fs, now)
            if reason is not None:
                report.skipped.append((planned, reason))
                continue
            try:
                fs.remove_file(planned.path)
            except SyncForgeError as error:
                report.skipped.append((planned, f"Could not delete: {error.message}"))
                continue
            report.deleted.append(planned)
            try:
                self._catalog.record_deletion(
                    volume_id, planned, at=self._clock(), reason="retention clean-up"
                )
            except SyncForgeError as error:
                report.unrecorded.append((planned, error.message))
        return report

    def _refusal(
        self, planned: StoredVersion, volume_id: VolumeId, fs: FileSystem, now: datetime
    ) -> str | None:
        fresh = {
            judged.copy.copy_id: judged
            for judged in judge(
                self._catalog.stored_versions(volume_id), now=now, policy=self._policy
            )
        }.get(planned.copy_id)
        if fresh is None:
            return "No longer an available copy in the catalog."
        if not fresh.prunable:
            return f"Now kept by the rules ({fresh.verdict})."
        if VERSIONS_FOLDER not in planned.path.parts:
            return "Not in a versions folder."
        try:
            entry = fs.stat(planned.path)
            if entry.size_bytes != planned.size_bytes:
                return "The file on the drive has another size."
            digest = hashlib.sha256()
            with fs.open_read(planned.path) as stream:
                while block := stream.read(BLOCK_SIZE):
                    digest.update(block)
        except EntryNotFoundError:
            return "The file is no longer on the drive."
        except SyncForgeError as error:
            return f"Could not check the file: {error.message}"
        if digest.hexdigest() != planned.sha256:
            return "The file on the drive has another content."
        return None
