"""External hard disks: recognised, refused until switched on for a trial (D11-e)."""

from datetime import timedelta
from pathlib import Path

import pytest
from tests.integration.lab_world import FakeProbe, Session, drive

from syncforge.application.first_run import DriveState, Progress, StopRequest
from syncforge.application.ports.volumes import DriveType
from syncforge.domain.enums import SetPolicy
from syncforge.infrastructure.drive_care import DriveCare
from syncforge.infrastructure.first_run import Choice, FirstRun, NotPossible
from syncforge.infrastructure.platform.common.external_drives import VARIABLE, may_hold_copies
from syncforge.infrastructure.protections import Protections
from syncforge.interfaces.cli.lab import OK

pytestmark = pytest.mark.integration

REMOVABLE, FIXED = DriveType.REMOVABLE, DriveType.FIXED
EXTERNAL, VIRTUAL, OTHER = DriveType.EXTERNAL, DriveType.VIRTUAL, DriveType.OTHER


@pytest.mark.parametrize(
    ("value", "accepted"),
    [
        (None, {REMOVABLE}),
        ("", {REMOVABLE}),
        ("1", {REMOVABLE}),
        ("usb", {REMOVABLE, EXTERNAL}),
        (" USB ", {REMOVABLE, EXTERNAL}),
        ("test", {REMOVABLE, EXTERNAL, VIRTUAL}),
    ],
)
def test_what_each_value_opens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str | None, accepted: set[DriveType]
) -> None:
    if value is None:
        monkeypatch.delenv(VARIABLE, raising=False)
    else:
        monkeypatch.setenv(VARIABLE, value)
    assert {k for k in DriveType if may_hold_copies(drive(tmp_path, kind=k))} == accepted


@pytest.mark.parametrize("kind", [EXTERNAL, VIRTUAL])
def test_a_trial_then_switched_off_again(
    lab: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: DriveType
) -> None:
    docs = tmp_path / "Documents"
    docs.mkdir()
    (docs / "lettre.txt").write_text("bonjour", encoding="utf-8")
    disk = drive(tmp_path / "E", label="DISQUE", kind=kind)
    probe, catalog, store = FakeProbe(disk), tmp_path / "lab.sqlite3", tmp_path / "store"
    setup = FirstRun(catalog, probe, pc_store=store, clock=lambda: lab.now)
    choice = Choice(docs, disk.mount_point, SetPolicy.VERSIONED)

    monkeypatch.delenv(VARIABLE, raising=False)
    (option,) = setup.drives()
    off = DriveState.EXTERNAL_OFF if kind is EXTERNAL else DriveState.NOT_REMOVABLE
    assert option.state is off and not option.usable
    with pytest.raises(NotPossible, match="ne peut pas écrire"):
        setup.start(choice, Progress(), StopRequest())
    assert lab("enroll", disk.mount_point, probe=probe) != OK
    assert list(Path(disk.mount_point).iterdir()) == []

    monkeypatch.setenv(VARIABLE, "test")
    started = setup.start(choice, Progress(), StopRequest())
    assert started.done and started.recovery_problem is None
    copy = Path(disk.mount_point) / "SyncForge Backups" / "Documents" / "lettre.txt"
    assert copy.read_text(encoding="utf-8") == "bonjour"

    # Switched off again: nothing more is written there, not even a clean-up.
    monkeypatch.delenv(VARIABLE)
    (docs / "lettre.txt").write_text("au revoir", encoding="utf-8")
    protections = Protections(catalog, probe, pc_store=store, clock=lambda: lab.now)
    with pytest.raises(NotPossible, match="ne peut pas écrire"):
        protections.run_now("Documents", Progress(), StopRequest())
    assert copy.read_text(encoding="utf-8") == "bonjour"
    (record,) = lab.registry.all_records()
    care = DriveCare(catalog, probe, clock=lambda: lab.now)
    with pytest.raises(NotPossible, match="type de disque"):
        care.cleanup(record.volume_id, [])
    recovery = Path(disk.mount_point) / ".syncforge" / "recovery" / "recovery-manifest.json"
    before = recovery.read_bytes()
    lab.now += timedelta(days=1)
    care.verify(record.volume_id, Progress(), StopRequest())  # reading stays possible
    assert recovery.read_bytes() == before
