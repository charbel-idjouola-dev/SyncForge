"""Windows volume probe, using the Win32 API through ``ctypes`` (no extra package).

* ``GetLogicalDrives``: which drive letters exist;
* ``GetDriveTypeW``: removable, fixed, network, optical...;
* ``GetVolumeInformationW``: label, serial number, file system, read-only flag;
* ``GetDiskFreeSpaceExW``: capacity.

Error dialogs such as "There is no disk in the drive" are disabled while probing.
Drive letters and labels are only reported, never used as an identity.
"""

import string
import sys

from syncforge.application.ports.volumes import DriveType, ProbedVolume
from syncforge.domain.volumes import SystemHints

DRIVE_REMOVABLE = 2
DRIVE_FIXED = 3
FILE_READ_ONLY_VOLUME = 0x00080000
SEM_FAILCRITICALERRORS = 0x0001
_BUFFER = 261


def format_serial(serial: int) -> str:
    """Format a volume serial number as Windows shows it (``1A2B-3C4D``)."""
    if not 0 <= serial <= 0xFFFFFFFF:
        raise ValueError("A volume serial number is a 32-bit unsigned integer.")
    return f"{serial >> 16:04X}-{serial & 0xFFFF:04X}"


def drive_letters(mask: int) -> tuple[str, ...]:
    """Decode the bit mask returned by ``GetLogicalDrives``."""
    return tuple(letter for index, letter in enumerate(string.ascii_uppercase) if mask >> index & 1)


def classify(drive_type: int) -> DriveType | None:
    """Map a ``GetDriveTypeW`` result; ``None`` means the drive is not probed."""
    if drive_type == DRIVE_REMOVABLE:
        return DriveType.REMOVABLE
    if drive_type == DRIVE_FIXED:
        return DriveType.FIXED
    return None


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class WindowsVolumeProbe:
        def list_volumes(self) -> tuple[ProbedVolume, ...]:
            previous = wintypes.DWORD()
            _kernel32.SetThreadErrorMode(SEM_FAILCRITICALERRORS, ctypes.byref(previous))
            try:
                found = (
                    self._probe(letter) for letter in drive_letters(_kernel32.GetLogicalDrives())
                )
                return tuple(volume for volume in found if volume is not None)
            finally:
                _kernel32.SetThreadErrorMode(previous.value, None)

        def _probe(self, letter: str) -> ProbedVolume | None:
            root = f"{letter}:\\"
            kind = classify(_kernel32.GetDriveTypeW(root))
            if kind is None:
                return None
            label = ctypes.create_unicode_buffer(_BUFFER)
            file_system = ctypes.create_unicode_buffer(_BUFFER)
            serial = wintypes.DWORD()
            max_component = wintypes.DWORD()
            flags = wintypes.DWORD()
            ready = _kernel32.GetVolumeInformationW(
                root,
                label,
                _BUFFER,
                ctypes.byref(serial),
                ctypes.byref(max_component),
                ctypes.byref(flags),
                file_system,
                _BUFFER,
            )
            if not ready:
                return None  # empty card reader, locked BitLocker volume...
            total = ctypes.c_ulonglong()
            capacity: int | None = None
            if _kernel32.GetDiskFreeSpaceExW(root, None, ctypes.byref(total), None):
                capacity = total.value
            return ProbedVolume(
                mount_point=root,
                label=label.value or None,
                drive_type=kind,
                read_only=bool(flags.value & FILE_READ_ONLY_VOLUME),
                hints=SystemHints(
                    volume_serial=format_serial(serial.value),
                    file_system=file_system.value or None,
                    capacity_bytes=capacity,
                ),
            )
