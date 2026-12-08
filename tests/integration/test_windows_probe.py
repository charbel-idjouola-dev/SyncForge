"""The real Windows probe, on the machine running the tests (Windows CI or PC).

On other systems this module defines no test.
"""

import shutil
import sys

import pytest

from syncforge.application.ports.volumes import DriveType

if sys.platform == "win32":
    from syncforge.infrastructure.platform.windows.probe import WindowsVolumeProbe

    @pytest.mark.windows
    def test_system_drive_is_reported() -> None:
        volumes = WindowsVolumeProbe().list_volumes()
        system = next(v for v in volumes if v.mount_point.upper() == "C:\\")
        assert system.drive_type is DriveType.FIXED
        assert system.hints.file_system == "NTFS"
        assert system.hints.volume_serial is not None
        assert len(system.hints.volume_serial) == 9
        assert system.hints.capacity_bytes == shutil.disk_usage("C:\\").total
        assert not system.read_only
        assert [v.mount_point for v in volumes] == sorted(v.mount_point for v in volumes)
