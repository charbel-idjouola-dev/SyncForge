"""Windows volume probe, using the Win32 API through ``ctypes`` (no extra package).

* ``GetLogicalDrives``: which drive letters exist;
* ``GetDriveTypeW``: removable, fixed, network, optical...;
* ``GetVolumeInformationW``: label, serial number, file system, read-only flag;
* ``GetDiskFreeSpaceExW``: capacity;
* ``DeviceIoControl``: the bus of a fixed disk (USB, SATA...) and its number, read
  without any access right to its content.

Error dialogs such as "There is no disk in the drive" are disabled while probing.
Drive letters and labels are only reported, never used as an identity.
"""

import os
import string
import sys

from syncforge.application.ports.volumes import DriveType, ProbedVolume
from syncforge.domain.volumes import SystemHints

DRIVE_REMOVABLE = 2
DRIVE_FIXED = 3
BUS_USB = 7
BUS_FILE_BACKED_VIRTUAL = 15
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


def classify_fixed(bus: int | None, disk: int | None, system_disk: int | None) -> DriveType:
    """What a disk Windows calls fixed really is (D11-e).

    Any doubt leaves it fixed, and SyncForge never writes on a fixed disk: an unknown
    bus or disk, an unknown system disk, or the disk Windows itself runs from.
    """
    if bus is None or disk is None or system_disk is None or disk == system_disk:
        return DriveType.FIXED
    if bus == BUS_USB:
        return DriveType.EXTERNAL
    if bus == BUS_FILE_BACKED_VIRTUAL:
        return DriveType.VIRTUAL
    return DriveType.FIXED


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _INVALID_HANDLE = ctypes.c_void_p(-1).value
    _SHARE_READ_WRITE = 0x3
    _OPEN_EXISTING = 3
    _STORAGE_QUERY_PROPERTY = 0x002D1400
    _STORAGE_GET_DEVICE_NUMBER = 0x002D1080
    _kernel32.CreateFileW.restype = ctypes.c_void_p
    _kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    _kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    _kernel32.DeviceIoControl.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]

    def _ask(letter: str, code: int, question: bytes, needed: int) -> bytes | None:
        """One question to the device behind a letter; ``None`` if it does not answer."""
        handle = _kernel32.CreateFileW(
            f"\\\\.\\{letter}:", 0, _SHARE_READ_WRITE, None, _OPEN_EXISTING, 0, None
        )
        if handle is None or handle == _INVALID_HANDLE:
            return None
        try:
            answer = ctypes.create_string_buffer(1024)
            returned = wintypes.DWORD()
            asked = ctypes.create_string_buffer(question, len(question)) if question else None
            answered = _kernel32.DeviceIoControl(
                handle,
                code,
                asked,
                len(question),
                answer,
                len(answer),
                ctypes.byref(returned),
                None,
            )
            if not answered or returned.value < needed:
                return None
            return answer.raw[: returned.value]
        finally:
            _kernel32.CloseHandle(handle)

    def bus_of(letter: str) -> int | None:
        """``BusType`` of STORAGE_DEVICE_DESCRIPTOR (offset 28)."""
        answer = _ask(letter, _STORAGE_QUERY_PROPERTY, bytes(12), 32)
        return None if answer is None else int.from_bytes(answer[28:32], "little")

    def disk_of(letter: str) -> int | None:
        """``DeviceNumber`` of STORAGE_DEVICE_NUMBER; none for a volume on several disks."""
        answer = _ask(letter, _STORAGE_GET_DEVICE_NUMBER, b"", 12)
        return None if answer is None else int.from_bytes(answer[4:8], "little")

    def _fixed_kind(letter: str) -> DriveType:
        system = os.environ.get("SYSTEMDRIVE", "")[:1].upper()
        if not system or letter == system:
            return DriveType.FIXED
        return classify_fixed(bus_of(letter), disk_of(letter), disk_of(system))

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
            if kind is DriveType.FIXED:
                kind = _fixed_kind(letter)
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
