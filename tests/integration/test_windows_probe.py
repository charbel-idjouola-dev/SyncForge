"""The real Windows probe, on the machine running the tests (Windows CI or PC).

On other systems this module defines no test.
"""

import os
import shutil
import subprocess
import sys
from collections.abc import Generator
from pathlib import Path

import pytest

from syncforge.application.ports.volumes import DriveType

if sys.platform == "win32":
    from tests.integration.lab_world import Session

    from syncforge.application.first_run import DriveState, Progress, StopRequest
    from syncforge.domain.enums import SetPolicy
    from syncforge.infrastructure.first_run import Choice, FirstRun
    from syncforge.infrastructure.platform.common.external_drives import VARIABLE
    from syncforge.infrastructure.platform.windows.probe import (
        BUS_FILE_BACKED_VIRTUAL,
        WindowsVolumeProbe,
        bus_of,
        disk_of,
    )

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
        assert bus_of("C") is not None and disk_of("C") is not None

    def diskpart(folder: Path, *commands: str) -> None:
        script = folder / "diskpart.txt"
        script.write_text("\n".join(commands), encoding="ascii")
        done = subprocess.run(
            ["diskpart", "/s", str(script)], capture_output=True, text=True, check=False
        )
        assert done.returncode == 0, done.stdout

    @pytest.fixture
    def virtual_disk(tmp_path: Path) -> Generator[str]:
        """A real 100 MB virtual disk. On the CI only: it needs administrator rights."""
        if os.environ.get("GITHUB_ACTIONS") != "true":
            pytest.skip("creates a virtual disk: on the CI only")
        file = tmp_path / "disk.vhd"
        diskpart(
            tmp_path,
            f'create vdisk file="{file}" maximum=100 type=expandable',
            f'select vdisk file="{file}"',
            "attach vdisk",
            "create partition primary",
            "format fs=ntfs quick label=SFTEST",
            "assign letter=V",
        )
        yield "V:\\"
        diskpart(tmp_path, f'select vdisk file="{file}"', "detach vdisk")

    @pytest.mark.windows
    def test_a_backup_on_a_real_virtual_disk(
        virtual_disk: str, lab: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert bus_of("V") == BUS_FILE_BACKED_VIRTUAL
        assert disk_of("V") not in (None, disk_of("C"))
        docs = tmp_path / "Documents"
        docs.mkdir()
        (docs / "lettre.txt").write_text("bonjour", encoding="utf-8")
        setup = FirstRun(tmp_path / "lab.sqlite3", WindowsVolumeProbe(), pc_store=tmp_path / "s")
        monkeypatch.delenv(VARIABLE, raising=False)
        states = {o.mount_point: o.state for o in setup.drives()}
        assert states[virtual_disk] is DriveState.NOT_REMOVABLE
        monkeypatch.setenv(VARIABLE, "test")
        states = {o.mount_point: o.state for o in setup.drives()}
        assert states[virtual_disk] is DriveState.NEW
        assert states["C:\\"] is DriveState.NOT_REMOVABLE  # never the disk of Windows
        choice = Choice(docs, virtual_disk, SetPolicy.VERSIONED)
        assert setup.start(choice, Progress(), StopRequest()).done
        copy = Path(virtual_disk) / "SyncForge Backups" / "Documents" / "lettre.txt"
        assert copy.read_text(encoding="utf-8") == "bonjour"
