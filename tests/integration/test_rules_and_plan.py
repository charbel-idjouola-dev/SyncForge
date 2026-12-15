"""Exclusion rules and the plan before a copy (milestone 09 i)."""

from pathlib import Path

import pytest
from tests.integration.lab_world import FakeProbe, Session, drive

from syncforge.application.exclusions import InvalidRule
from syncforge.application.first_run import Progress, StopRequest
from syncforge.domain.enums import SetPolicy
from syncforge.infrastructure.decisions import Decisions
from syncforge.infrastructure.first_run import Choice, FirstRun, NotPossible
from syncforge.infrastructure.protections import Protections
from syncforge.interfaces.cli.lab import OK

pytestmark = pytest.mark.integration


@pytest.fixture
def documents(tmp_path: Path) -> Path:
    docs = tmp_path / "Documents"
    (docs / "Brouillons" / "Anciens").mkdir(parents=True)
    (docs / "lettre.txt").write_text("bonjour", encoding="utf-8")
    (docs / "Brouillons" / "Anciens" / "vieux.txt").write_text("vieux", encoding="utf-8")
    (docs / "Brouillons" / "garde.txt").write_text("garde", encoding="utf-8")
    return docs


def protected(
    tmp_path: Path, lab: Session, documents: Path, policy: SetPolicy
) -> tuple[FakeProbe, Path, Protections]:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    FirstRun(
        tmp_path / "lab.sqlite3", probe, pc_store=tmp_path / "store", clock=lambda: lab.now
    ).start(Choice(documents, key.mount_point, policy), Progress(), StopRequest())
    service = Protections(
        tmp_path / "lab.sqlite3", probe, pc_store=tmp_path / "store", clock=lambda: lab.now
    )
    return probe, Path(key.mount_point), service


def files_on(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def test_rules_are_kept_once_and_checked(lab: Session, tmp_path: Path, documents: Path) -> None:
    _, _, service = protected(tmp_path, lab, documents, SetPolicy.VERSIONED)
    assert service.add_rule("Documents", " *.TMP ") == "*.TMP"
    assert service.add_rule("Documents", "Brouillons\\Anciens\\") == "Brouillons/Anciens"
    service.add_rule("Documents", "*.TMP")
    assert service.rules("Documents") == ("*.TMP", "Brouillons/Anciens")
    with pytest.raises(InvalidRule):
        service.add_rule("Documents", "../ailleurs")
    service.remove_rule("Documents", "*.TMP")
    assert service.rules("Documents") == ("Brouillons/Anciens",)
    with pytest.raises(NotPossible, match="n'est pas suivi"):
        service.rules("Inconnu")


def test_a_backup_no_longer_copies_what_is_excluded_and_keeps_old_copies(
    lab: Session, tmp_path: Path, documents: Path
) -> None:
    probe, root, service = protected(tmp_path, lab, documents, SetPolicy.VERSIONED)
    copy = root / "SyncForge Backups" / "Documents"
    service.add_rule("Documents", "Brouillons/Anciens")
    service.add_rule("Documents", "*.tmp")
    (documents / "brouillon.tmp").write_text("temp", encoding="utf-8")
    (documents / "Brouillons" / "Anciens" / "vieux.txt").write_text("vieux v2", encoding="utf-8")
    (documents / "Brouillons" / "Anciens" / "nouveau.txt").write_text("n", encoding="utf-8")
    outcome = service.run_now("Documents", Progress(), StopRequest())
    assert outcome.done and outcome.copied == 0
    assert not (copy / "brouillon.tmp").exists()
    assert not (copy / "Brouillons" / "Anciens" / "nouveau.txt").exists()
    # The copy made before the rule stays, as it was, restorable.
    assert (copy / "Brouillons" / "Anciens" / "vieux.txt").read_text(encoding="utf-8") == "vieux"
    # The lab, and so the automatic tasks, follow the same rules.
    (documents / "autre.tmp").write_text("t", encoding="utf-8")
    assert lab("backup", str(documents), str(root), probe=probe) == OK
    assert not (copy / "autre.tmp").exists()


def test_a_mirror_never_proposes_to_delete_what_is_excluded(
    lab: Session, tmp_path: Path, documents: Path
) -> None:
    probe, root, service = protected(tmp_path, lab, documents, SetPolicy.MIRROR)
    mirror = root / "SyncForge Mirrors" / "Documents"
    service.add_rule("Documents mirror", "Brouillons/Anciens")
    outcome = service.run_now("Documents mirror", Progress(), StopRequest())
    assert outcome.done and outcome.deletions_waiting == 0
    decisions = Decisions(tmp_path / "lab.sqlite3", probe, pc_store=tmp_path / "store")
    assert decisions.find_deletions("Documents mirror").deletions == ()
    lab.answer = "YES"
    assert lab("mirror", str(documents), str(root), probe=probe) == OK
    assert (mirror / "Brouillons" / "Anciens" / "vieux.txt").is_file()
    assert not (mirror / "SyncForge Trash").exists()
    # A real deletion is still proposed, and applying it leaves the excluded copy alone
    # and copies nothing excluded.
    (documents / "lettre.txt").unlink()
    (documents / "Brouillons" / "Anciens" / "nouveau.txt").write_text("n", encoding="utf-8")
    proposal = decisions.find_deletions("Documents mirror")
    assert [str(d.path) for d in proposal.deletions] == ["lettre.txt"]
    assert decisions.apply(proposal, [d.path for d in proposal.deletions]).done
    assert (mirror / "Brouillons" / "Anciens" / "vieux.txt").is_file()
    assert not (mirror / "lettre.txt").exists()
    assert not (mirror / "Brouillons" / "Anciens" / "nouveau.txt").exists()


def test_rules_are_not_offered_for_a_two_way_yet(
    lab: Session, tmp_path: Path, documents: Path
) -> None:
    _, _, service = protected(tmp_path, lab, documents, SetPolicy.TWO_WAY)
    with pytest.raises(NotPossible, match="deux sens"):
        service.add_rule("Documents sync", "*.tmp")


def test_the_plan_of_a_backup_writes_nothing(lab: Session, tmp_path: Path, documents: Path) -> None:
    _, root, service = protected(tmp_path, lab, documents, SetPolicy.VERSIONED)
    service.add_rule("Documents", "*.tmp")
    service.add_rule("Documents", "Brouillons/Anciens")  # copied before: not "deleted"
    (documents / "nouveau.txt").write_text("12345", encoding="utf-8")
    (documents / "lettre.txt").write_text("bonjour v2", encoding="utf-8")
    (documents / "Brouillons" / "garde.txt").unlink()
    (documents / "x.tmp").write_text("t", encoding="utf-8")
    before = files_on(root)
    plan = service.preview("Documents")
    assert plan.new == ("nouveau.txt",) and plan.modified == ("lettre.txt",)
    assert plan.deleted == ("Brouillons/garde.txt",)
    assert plan.unchanged == 0  # the only unchanged file is now excluded
    assert plan.bytes_to_copy == 15 and plan.enough_space and not plan.nothing_to_copy
    assert plan.rules == ("*.tmp", "Brouillons/Anciens")
    assert files_on(root) == before


def test_a_backup_plan_shows_a_rename_as_a_new_copy(
    lab: Session, tmp_path: Path, documents: Path
) -> None:
    """A backup does not rename on the drive: the new name is copied, the old copy stays."""
    _, _, service = protected(tmp_path, lab, documents, SetPolicy.VERSIONED)
    (documents / "lettre.txt").rename(documents / "courrier.txt")
    plan = service.preview("Documents")
    assert plan.moved == () and plan.new == ("courrier.txt",)
    assert plan.deleted == ("lettre.txt",) and plan.bytes_to_copy == 7


def test_the_plan_of_a_mirror_shows_moves_and_deletions(
    lab: Session, tmp_path: Path, documents: Path
) -> None:
    _, _, service = protected(tmp_path, lab, documents, SetPolicy.MIRROR)
    (documents / "lettre.txt").rename(documents / "courrier.txt")
    (documents / "Brouillons" / "garde.txt").unlink()
    plan = service.preview("Documents mirror")
    assert plan.moved == (("lettre.txt", "courrier.txt"),)
    assert plan.deleted == ("Brouillons/garde.txt",) and plan.new == ()
    assert plan.bytes_to_copy == 0


def test_the_plan_of_a_two_way_shows_both_sides(
    lab: Session, tmp_path: Path, documents: Path
) -> None:
    _, root, service = protected(tmp_path, lab, documents, SetPolicy.TWO_WAY)
    key_side = root / "SyncForge Sync" / "Documents"
    (key_side / "de-la-cle.txt").write_text("cle", encoding="utf-8")
    (key_side / "lettre.txt").unlink()
    (documents / "du-pc.txt").write_text("pc", encoding="utf-8")
    before = files_on(root)
    plan = service.preview("Documents sync")
    assert plan.new == ("du-pc.txt",) and plan.to_computer == ("de-la-cle.txt",)
    assert plan.deleted_on_drive == ("lettre.txt",) and plan.bytes_to_copy == 2
    assert files_on(root) == before and not (documents / "de-la-cle.txt").exists()


def test_the_plan_needs_the_drive(lab: Session, tmp_path: Path, documents: Path) -> None:
    protected(tmp_path, lab, documents, SetPolicy.VERSIONED)
    unplugged = Protections(tmp_path / "lab.sqlite3", FakeProbe(), pc_store=tmp_path / "s")
    with pytest.raises(NotPossible, match="pas branchée"):
        unplugged.preview("Documents")
