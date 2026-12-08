"""Integrity check: read back every copy of a volume and compare its SHA-256 (D04.2).

Read-only on the drive. A damaged copy becomes ``suspect`` and a missing one
``missing`` in the catalog: neither is ever used as a valid copy again (not for
"unchanged" in a backup, not for clean-up, not in the recovery manifest), so the
next backup copies the file again. Nothing is deleted.
"""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from syncforge.application.errors import EntryNotFoundError, InvalidOperationError, SyncForgeError
from syncforge.application.ports.filesystem import FileSystem
from syncforge.application.ports.integrity import CopyToCheck, IntegrityCatalog
from syncforge.application.tasks.protocols import CancellationToken
from syncforge.domain.enums import CopyCheck
from syncforge.domain.identifiers import VolumeId
from syncforge.domain.volumes import Identification

BLOCK_SIZE = 1024 * 1024


@dataclass(slots=True)
class IntegrityReport:
    results: list[tuple[CopyToCheck, CopyCheck]] = field(
        default_factory=list[tuple[CopyToCheck, CopyCheck]]
    )
    cancelled: bool = False
    bytes_read: int = 0

    def count(self, check: CopyCheck) -> int:
        return sum(1 for _, c in self.results if c is check)

    @property
    def healthy(self) -> bool:
        return not self.cancelled and all(c is CopyCheck.VERIFIED for _, c in self.results)


class _NeverCancelled:
    @property
    def is_cancellation_requested(self) -> bool:
        return False


class IntegrityChecker:
    def __init__(
        self,
        catalog: IntegrityCatalog,
        *,
        clock: Callable[[], datetime],
        cancellation: CancellationToken | None = None,
    ) -> None:
        self._catalog = catalog
        self._clock = clock
        self._cancellation = cancellation or _NeverCancelled()

    def check(
        self, volume_id: VolumeId, fs: FileSystem, identification: Identification
    ) -> IntegrityReport:
        if not identification.writes_allowed or identification.volume_id != volume_id:
            raise InvalidOperationError("The drive is not recognised with certainty: not checked.")
        started = self._clock()
        report = IntegrityReport()
        for copy in self._catalog.copies_to_check(volume_id):
            if self._cancellation.is_cancellation_requested:
                report.cancelled = True
                break
            report.results.append((copy, self._check_one(copy, fs, report)))
        self._catalog.record_checks(
            volume_id, report.results, started_at=started, finished_at=self._clock()
        )
        return report

    @staticmethod
    def _check_one(copy: CopyToCheck, fs: FileSystem, report: IntegrityReport) -> CopyCheck:
        try:
            entry = fs.stat(copy.path)
            if entry.size_bytes != copy.size_bytes:
                return CopyCheck.DAMAGED
            digest = hashlib.sha256()
            with fs.open_read(copy.path) as stream:
                while block := stream.read(BLOCK_SIZE):
                    digest.update(block)
                    report.bytes_read += len(block)
        except EntryNotFoundError:
            return CopyCheck.MISSING
        except SyncForgeError:
            return CopyCheck.DAMAGED
        return CopyCheck.VERIFIED if digest.hexdigest() == copy.sha256 else CopyCheck.DAMAGED
