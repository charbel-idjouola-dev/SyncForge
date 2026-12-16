"""Contract for discovering the volumes connected to this computer."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from syncforge.domain.volumes import SystemHints


class DriveType(StrEnum):
    REMOVABLE = "removable"
    FIXED = "fixed"
    """A disk of the computer, or one whose connection is not known for certain."""
    EXTERNAL = "external"
    """A USB hard disk: Windows calls it fixed, its bus says otherwise (D11-e)."""
    VIRTUAL = "virtual"
    """A disk kept in a file (VHD), used to rehearse an external disk."""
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
