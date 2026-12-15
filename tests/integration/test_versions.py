"""The versions of one file (milestone 09 n, D09-h)."""

from datetime import timedelta
from pathlib import Path

import pytest
from tests.integration.lab_world import FakeProbe, Session, drive
from tests.integration.test_protected_data import World as ProtectedWorld

from syncforge.application.first_run import Progress, StopRequest
from syncforge.application.versions import DiffKind, FileHistory, VersionState
from syncforge.domain.enums import SetPolicy
from syncforge.infrastructure.catalog.retention import SqliteRetentionCatalog
from syncforge.infrastructure.drive_care import DriveCare
from syncforge.infrastructure.versions import NotPossible, Versions

pytestmark = pytest.mark.integration


class World(ProtectedWorld):
    def __init__(self, tmp_path: Path, lab: Session, policy: SetPolicy = SetPolicy.VERSIONED):
        super().__init__(tmp_path, lab)
        self.protect(policy)
        self.opened = tmp_path / "opened"
        self.versions = Versions(
            self.catalog_path, self.probe, open_folder=self.opened, clock=self.clock
        )

    def change(self, text: str, name: str = "lettre.txt") -> None:
        self.lab.now += timedelta(hours=1)
        (self.docs / name).write_bytes(text.encode())  # the same bytes on Windows (no CRLF)
        assert self.protections.run_now(self.name(), Progress(), StopRequest()).done

    def name(self) -> str:
        (folder,) = self.data.folders()
        return folder.protections[0].name

    def history(self, name: str = "lettre.txt") -> FileHistory:
        return self.versions.history(str(self.docs), name)

    def drive_files(self) -> dict[str, bytes]:
        root = Path(self.key.mount_point)
        return {str(p): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_every_version_is_listed_newest_first(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.change("bonjour\nmonde\n")
    world.change("bonjour\nle monde\n")
    versions = world.history().versions
    assert [v.size_bytes for v in versions] == [17, 14, 7]
    assert [v.current for v in versions] == [True, False, False]
    first = versions[0]
    assert first.protection == "Documents" and first.drive_label == "KEY"
    assert first.state is VersionState.AVAILABLE and first.can_protect
    assert first.path_on_drive == "SyncForge Backups/Documents/lettre.txt"
    assert versions[1].path_on_drive.startswith("SyncForge Backups/Documents/SyncForge Versions/")


def test_a_version_is_protected_then_no_longer(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.change("autre")
    old = world.history().versions[1]
    world.versions.set_protected(old, True)
    assert world.history().versions[1].protected
    (record,) = [r for r in lab.registry.all_records() if r.label == "KEY"]
    stored = SqliteRetentionCatalog(lab.catalog).stored_versions(record.volume_id)
    assert [v.protected for v in stored if v.sha256 == old.sha256] == [True]  # for the clean-up
    world.versions.set_protected(world.history().versions[1], False)
    assert not world.history().versions[1].protected


def test_open_and_export_copy_and_change_nothing_on_the_drive(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.change("version deux")
    before = world.drive_files()
    old = world.history().versions[1]
    opened = world.versions.open_copy(old, "lettre.txt")
    assert opened.parent == world.opened and opened.read_text(encoding="utf-8") == "bonjour"
    assert opened.name.startswith("lettre (version du ") and opened.suffix == ".txt"
    again = world.versions.open_copy(old, "lettre.txt")
    assert again != opened  # never over an earlier one
    target = tmp_path / "export" / "lettre ancienne.txt"
    assert world.versions.export(old, target).read_text(encoding="utf-8") == "bonjour"
    with pytest.raises(NotPossible, match="existe déjà"):
        world.versions.export(old, target)
    with pytest.raises(NotPossible, match="pas le support"):
        world.versions.export(old, Path(world.key.mount_point) / "ici.txt")
    assert world.versions.location(old) == (Path(world.key.mount_point) / old.path_on_drive).parent
    assert world.drive_files() == before


def test_a_damaged_copy_is_refused_and_nothing_is_left(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    (current,) = world.history().versions
    copy = Path(world.key.mount_point) / current.path_on_drive
    copy.write_text("BONJOUR", encoding="utf-8")  # same size, other content
    target = tmp_path / "export.txt"
    with pytest.raises(NotPossible, match="abîmée"):
        world.versions.export(current, target)
    assert not target.exists()
    (record,) = [r for r in lab.registry.all_records() if r.label == "KEY"]
    DriveCare(world.catalog_path, world.probe, clock=world.clock).verify(
        record.volume_id, Progress(), StopRequest()
    )
    (found,) = world.history().versions
    assert found.state is VersionState.SUSPECT and not found.readable
    with pytest.raises(NotPossible, match="abîmée ou absente"):
        world.versions.open_copy(found, "lettre.txt")


def test_the_drive_is_needed_and_recognised(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    (current,) = world.history().versions
    unplugged = Versions(world.catalog_path, FakeProbe(), open_folder=world.opened)
    with pytest.raises(NotPossible, match="Branchez « KEY »"):
        unplugged.open_copy(current, "lettre.txt")
    stranger = drive(tmp_path / "F", label="AUTRE")  # same serial, no SyncForge folder
    (Path(stranger.mount_point) / current.path_on_drive).parent.mkdir(parents=True)
    (Path(stranger.mount_point) / current.path_on_drive).write_text("bonjour", encoding="utf-8")
    elsewhere = Versions(world.catalog_path, FakeProbe(stranger), open_folder=world.opened)
    with pytest.raises(NotPossible, match="pas reconnu avec certitude"):
        elsewhere.open_copy(current, "lettre.txt")
    assert not world.opened.exists()


def test_two_texts_are_compared_line_by_line(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    world.change("un\ndeux\ntrois\n")
    world.change("un\nDEUX\ntrois\nquatre\n")
    newest, middle, _ = world.history().versions
    result = world.versions.compare(newest, middle)  # any order: the older first
    assert result.older == middle and result.kind is DiffKind.TEXT
    assert "- deux" in result.lines and "+ DEUX" in result.lines and "+ quatre" in result.lines
    assert (result.added, result.removed) == (2, 1)
    assert world.versions.compare(middle, middle).kind is DiffKind.SAME


def test_other_files_are_compared_by_their_facts(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab)
    (world.docs / "image.bin").write_bytes(b"\x00\x01\x02")
    assert world.protections.run_now("Documents", Progress(), StopRequest()).done
    lab.now += timedelta(hours=1)
    (world.docs / "image.bin").write_bytes(b"\x00\x01\x03\x04")
    assert world.protections.run_now("Documents", Progress(), StopRequest()).done
    newer, older = world.history("image.bin").versions
    assert world.versions.compare(older, newer).kind is DiffKind.FACTS


def test_a_two_way_file_has_its_drive_copy_and_kept_copies(lab: Session, tmp_path: Path) -> None:
    world = World(tmp_path, lab, SetPolicy.TWO_WAY)
    world.change("changé sur l'ordinateur")
    versions = world.history().versions
    assert versions[0].current and versions[0].policy is SetPolicy.TWO_WAY
    assert versions[0].path_on_drive == "SyncForge Sync/Documents/lettre.txt"
    assert not versions[0].can_protect
    with pytest.raises(NotPossible, match="sauvegarde ou d'un miroir"):
        world.versions.set_protected(versions[0], True)
    kept = [v for v in versions if not v.current]
    assert kept and kept[0].size_bytes == 7  # the old "bonjour", in SyncForge Versions
    opened = world.versions.open_copy(kept[0], "lettre.txt")
    assert opened.read_text(encoding="utf-8") == "bonjour"
