"""Copy a followed folder now, stop following it, resume it (milestone 09 g)."""

from pathlib import Path

import pytest
from tests.integration.lab_world import FakeProbe, Session, drive

from syncforge.application.first_run import Progress, StopRequest
from syncforge.application.overview import Protection
from syncforge.domain.enums import SetPolicy
from syncforge.infrastructure.decisions import Decisions
from syncforge.infrastructure.first_run import Choice, FirstRun, NotPossible
from syncforge.infrastructure.overview import load_overview
from syncforge.infrastructure.protections import Protections
from syncforge.infrastructure.restoring import Restorer
from syncforge.interfaces.cli.lab import OK, REFUSED

pytestmark = pytest.mark.integration


@pytest.fixture
def documents(tmp_path: Path) -> Path:
    docs = tmp_path / "Documents"
    (docs / "Factures").mkdir(parents=True)
    (docs / "lettre.txt").write_text("bonjour", encoding="utf-8")
    (docs / "Factures" / "janvier.txt").write_text("janvier!", encoding="utf-8")
    return docs


def protected(
    tmp_path: Path, lab: Session, documents: Path, *policies: SetPolicy
) -> tuple[FakeProbe, Path, Protections]:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    setup = FirstRun(
        tmp_path / "lab.sqlite3", probe, pc_store=tmp_path / "store", clock=lambda: lab.now
    )
    for policy in policies or (SetPolicy.VERSIONED,):
        assert setup.start(
            Choice(documents, key.mount_point, policy), Progress(), StopRequest()
        ).done
    service = Protections(
        tmp_path / "lab.sqlite3", probe, pc_store=tmp_path / "store", clock=lambda: lab.now
    )
    return probe, Path(key.mount_point), service


def files_on(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def test_copy_now_copies_only_what_changed(lab: Session, tmp_path: Path, documents: Path) -> None:
    probe, root, service = protected(tmp_path, lab, documents)
    (documents / "lettre.txt").write_text("bonjour v2", encoding="utf-8")
    (documents / "nouveau.txt").write_text("neuf", encoding="utf-8")
    progress = Progress()
    outcome = service.run_now("Documents", progress, StopRequest())
    assert outcome.done and outcome.copied == 2 and outcome.recovery_problem is None
    assert progress.done == 2  # the unchanged file is not even read
    copy = root / "SyncForge Backups" / "Documents"
    assert (copy / "lettre.txt").read_text(encoding="utf-8") == "bonjour v2"
    (old,) = (copy / "SyncForge Versions").rglob("lettre*.txt")
    assert old.read_text(encoding="utf-8") == "bonjour"
    folder = next(f for f in load_overview(lab.catalog, probe, lab.now).folders)
    assert folder.drive_connected and not folder.stopped


def test_a_mirror_copied_now_leaves_deletions_to_the_decisions_page(
    lab: Session, tmp_path: Path, documents: Path
) -> None:
    probe, root, service = protected(tmp_path, lab, documents, SetPolicy.MIRROR)
    (documents / "lettre.txt").unlink()
    outcome = service.run_now("Documents mirror", Progress(), StopRequest())
    assert outcome.done and outcome.deletions_waiting == 1
    mirror = root / "SyncForge Mirrors" / "Documents"
    assert (mirror / "lettre.txt").read_text(encoding="utf-8") == "bonjour"
    assert not (mirror / "SyncForge Trash").exists()
    decisions = Decisions(tmp_path / "lab.sqlite3", probe, pc_store=tmp_path / "store")
    proposal = decisions.find_deletions("Documents mirror")
    assert [str(d.path) for d in proposal.deletions] == ["lettre.txt"]


def test_a_two_way_copied_now_goes_both_ways_and_deletes_nothing(
    lab: Session, tmp_path: Path, documents: Path
) -> None:
    _, root, service = protected(tmp_path, lab, documents, SetPolicy.TWO_WAY)
    key_side = root / "SyncForge Sync" / "Documents"
    (key_side / "depuis-la-cle.txt").write_text("autre PC", encoding="utf-8")
    (documents / "Factures" / "janvier.txt").unlink()
    outcome = service.run_now("Documents sync", Progress(), StopRequest())
    assert outcome.done and outcome.to_computer == 1 and outcome.deletions_waiting == 1
    assert (documents / "depuis-la-cle.txt").read_text(encoding="utf-8") == "autre PC"
    assert (key_side / "Factures" / "janvier.txt").is_file()


def test_copy_now_needs_its_own_drive(lab: Session, tmp_path: Path, documents: Path) -> None:
    _, _, service = protected(tmp_path, lab, documents)
    unplugged = Protections(tmp_path / "lab.sqlite3", FakeProbe(), pc_store=tmp_path / "store")
    with pytest.raises(NotPossible, match="pas branchée"):
        unplugged.run_now("Documents", Progress(), StopRequest())
    other = drive(tmp_path / "E", label="AUTRE")
    elsewhere = Protections(tmp_path / "lab.sqlite3", FakeProbe(other), pc_store=tmp_path / "s")
    with pytest.raises(NotPossible, match="pas branchée"):
        elsewhere.run_now("Documents", Progress(), StopRequest())
    assert list(Path(other.mount_point).iterdir()) == []
    with pytest.raises(NotPossible, match="n'est pas suivi"):
        service.run_now("Inconnu", Progress(), StopRequest())


def test_a_stop_request_stops_the_copy(lab: Session, tmp_path: Path, documents: Path) -> None:
    _, _, service = protected(tmp_path, lab, documents)
    (documents / "lettre.txt").write_text("bonjour v2", encoding="utf-8")
    stop = StopRequest()
    stop.request()
    outcome = service.run_now("Documents", Progress(), stop)
    assert outcome.status == "cancelled" and outcome.copied == 0


def test_stop_following_keeps_everything_and_nothing_copies_it_any_more(
    lab: Session, tmp_path: Path, documents: Path
) -> None:
    probe, root, service = protected(
        tmp_path, lab, documents, SetPolicy.VERSIONED, SetPolicy.MIRROR
    )
    assert lab("schedule-backup", "Documents", probe=probe) == OK
    before = files_on(root)
    lab.now = lab.now.replace(hour=12)
    service.stop_following("Documents")
    service.stop_following("Documents")  # twice changes nothing
    (documents / "lettre.txt").write_text("bonjour v2", encoding="utf-8")

    with pytest.raises(NotPossible, match="n'est plus suivi"):
        service.run_now("Documents", Progress(), StopRequest())
    assert lab("backup", str(documents), str(root), probe=probe) == REFUSED
    assert "stopped in the application" in lab.output
    assert lab("run-due", probe=probe) == OK
    assert "backup 'Documents': stopped in the application, not run." in lab.output
    assert files_on(root) == before  # nothing erased, nothing copied

    view = load_overview(lab.catalog, probe, lab.now)
    stopped = next(f for f in view.folders if f.name == "Documents")
    assert stopped.stopped_at == lab.now
    assert all(item.subject != "Documents" for item in view.attention)
    assert view.next_automatic_run is None  # its task no longer counts
    assert view.protection is not Protection.NOTHING  # the mirror is still followed
    service.stop_following("Documents mirror")
    view = load_overview(lab.catalog, probe, lab.now)
    assert view.protection is Protection.NOTHING
    decisions = Decisions(tmp_path / "lab.sqlite3", probe, pc_store=tmp_path / "store")
    assert decisions.folders() == []
    restorer = Restorer(tmp_path / "lab.sqlite3", probe, protection_root=tmp_path / "p")
    assert {b.name for b in restorer.backups()} >= {"Documents", "Documents mirror"}
    assert {str(f.path) for f in restorer.files("Documents")} >= {"lettre.txt"}

    service.resume("Documents")
    outcome = service.run_now("Documents", Progress(), StopRequest())
    assert outcome.done and outcome.copied == 1
    assert lab("backup", str(documents), str(root), probe=probe) == OK
