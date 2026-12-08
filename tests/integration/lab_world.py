"""A lab catalog driven like the command line, with a fake probe on temporary folders."""

import io
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from syncforge.application.ports.volumes import DriveType, ProbedVolume
from syncforge.domain.volumes import SystemHints
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.interfaces.cli.lab import Lab, run

HINTS = SystemHints("C052-0E64", "FAT32", 4_000_000_000)


class FakeProbe:
    def __init__(self, *volumes: ProbedVolume) -> None:
        self.volumes = volumes

    def list_volumes(self) -> tuple[ProbedVolume, ...]:
        return self.volumes


def drive(
    root: Path,
    *,
    label: str = "KEY",
    kind: DriveType = DriveType.REMOVABLE,
    read_only: bool = False,
    hints: SystemHints = HINTS,
) -> ProbedVolume:
    root.mkdir(exist_ok=True)
    return ProbedVolume(str(root), label, kind, read_only, hints)


class Session:
    """One lab catalog, driven like the command line."""

    def __init__(self, catalog: sqlite3.Connection, protection_root: Path) -> None:
        self.catalog = catalog
        self.protection_root = protection_root
        self.answer = "YES"
        self.output = ""
        self.now = datetime(2026, 12, 8, tzinfo=UTC)

    def __call__(self, *argv: str, probe: FakeProbe) -> int:
        out = io.StringIO()
        lab = Lab(
            probe,
            self.catalog,
            out,
            lambda _: self.answer,
            lambda: self.now,
            self.protection_root,
            self.protection_root.parent / "store",
        )
        code = run(lab, list(argv))
        self.output = out.getvalue()
        return code

    @property
    def registry(self) -> SqliteVolumeRegistry:
        return SqliteVolumeRegistry(self.catalog)
