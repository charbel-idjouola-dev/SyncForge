"""Pure helpers of the Windows probe (run on every OS)."""

import pytest

from syncforge.application.ports.volumes import DriveType
from syncforge.infrastructure.platform.windows.probe import (
    classify,
    classify_fixed,
    drive_letters,
    format_serial,
)


def test_serial_is_formatted_like_windows() -> None:
    assert format_serial(0x1A2B3C4D) == "1A2B-3C4D"
    assert format_serial(0) == "0000-0000"
    assert format_serial(0xFFFFFFFF) == "FFFF-FFFF"


@pytest.mark.parametrize("value", [-1, 0x1_0000_0000])
def test_serial_out_of_range(value: int) -> None:
    with pytest.raises(ValueError, match="32-bit"):
        format_serial(value)


def test_drive_letters_from_mask() -> None:
    assert drive_letters(0) == ()
    assert drive_letters(0b10100) == ("C", "E")
    assert drive_letters(1 << 25) == ("Z",)


def test_only_local_disks_are_probed() -> None:
    assert classify(2) is DriveType.REMOVABLE
    assert classify(3) is DriveType.FIXED
    for other in (0, 1, 4, 5, 6):  # unknown, no root, network, optical, RAM disk
        assert classify(other) is None


@pytest.mark.parametrize(
    ("bus", "disk", "system", "kind"),
    [
        (7, 1, 0, DriveType.EXTERNAL),
        (15, 1, 0, DriveType.VIRTUAL),
        (11, 1, 0, DriveType.FIXED),  # SATA
        (17, 1, 0, DriveType.FIXED),  # NVMe
        (7, 0, 0, DriveType.FIXED),  # Windows itself runs from this USB disk
        (None, 1, 0, DriveType.FIXED),
        (7, None, 0, DriveType.FIXED),
        (7, 1, None, DriveType.FIXED),
    ],
)
def test_a_fixed_disk_is_external_only_when_certain(
    bus: int | None, disk: int | None, system: int | None, kind: DriveType
) -> None:
    assert classify_fixed(bus, disk, system) is kind
