"""Contract for discovering the volumes connected to this computer."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from syncforge.domain.volumes import SystemHints


class DriveType(StrEnum):
    REMOVABLE = "removable"
    FIXED = "fixed"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class ProbedVolume:
    """A mounted volume as reported by the operating system."""

    mount_point: str
    label: str | None
    drive_type: DriveType
    read_only: bool
    hints: SystemHints


class VolumeProbe(Protocol):
    def list_volumes(self) -> tuple[ProbedVolume, ...]:
        """Mounted local volumes that are ready, sorted by mount point.

        Network drives, optical drives and empty card readers are left out.
        """
        ...
