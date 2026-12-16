"""The first-run assistant: five steps, nothing written before the confirmation."""

from collections.abc import Callable
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from tests.integration.lab_world import FakeProbe, Session, drive

from syncforge.application.ports.volumes import DriveType
from syncforge.domain.enums import SetPolicy
from syncforge.infrastructure.first_run import FirstRun
from syncforge.interfaces.desktop.assistant import Assistant
from syncforge.interfaces.desktop.background import Done, immediately

pytestmark = pytest.mark.desktop


class Answers:
    def __init__(self, yes: bool = True) -> None:
        self.yes = yes
        self.asked: list[str] = []

    def __call__(self, title: str, text: str) -> bool:
        self.asked.append(text)
        return self.yes


class Later:
    """A runner that keeps the work until the test lets it run."""

    def __init__(self) -> None:
        self.waiting: list[tuple[Callable[[], object], Done]] = []

    def __call__(self, work: Callable[[], object], done: Done) -> None:
        self.waiting.append((work, done))

    def finish(self) -> None:
        work, done = self.waiting.pop(0)
        try:
            result = work()
        except Exception as error:
            done(error)
        else:
            done(result)


@pytest.fixture
def documents(tmp_path: Path) -> Path:
    docs = tmp_path / "Documents"
    docs.mkdir()
    (docs / "lettre.txt").write_text("bonjour", encoding="utf-8")
    (docs / "photo.jpg").write_bytes(b"x" * 100)
    return docs


def assistant(
    lab: Session,
    tmp_path: Path,
    probe: FakeProbe,
    folder: Path | None,
    answers: Answers,
    *,
    run: Callable[[Callable[[], object], Done], None] = immediately,
    done: list[bool] | None = None,
) -> Assistant:
    service = FirstRun(
        tmp_path / "lab.sqlite3", probe, pc_store=tmp_path / "store", clock=lambda: lab.now
    )
    calls = done if done is not None else []
    return Assistant(
        service,
        run,
        lambda: lab.now,
        chooser=lambda _: folder,
        confirm=answers,
        on_done=lambda: calls.append(True),
    )


def to_simulation(shown: Assistant, policy: SetPolicy = SetPolicy.VERSIONED) -> None:
    shown.folder_button.click()
    shown.next_button.click()
    assert shown.step == 1
    shown.next_button.click()
    shown.policy_buttons[policy].setChecked(True)
    shown.next_button.click()
    assert shown.step == 3


def test_protect_a_folder_from_start_to_end(
    qapp: QApplication, lab: Session, tmp_path: Path, documents: Path
) -> None:
    key = drive(tmp_path / "D", label="MACLE")
    answers, done = Answers(), list[bool]()
    shown = assistant(lab, tmp_path, FakeProbe(key), documents, answers, done=done)
    assert shown.step == 0 and not shown.next_button.isEnabled()
    shown.folder_button.click()
    assert shown.folder_list.item(0).text() == str(documents)
    shown.next_button.click()
    assert shown.drive_list.count() == 1 and "« MACLE »" in shown.drive_list.item(0).text()
    assert "nouvelle" in shown.drive_list.item(0).text()
    shown.next_button.click()
    assert shown.policy is SetPolicy.VERSIONED  # the default
    shown.next_button.click()
    text = shown.simulation_text.text()
    assert "À copier vers la clé : 2 fichiers, 107 octets" in text
    assert "La clé sera d'abord préparée" in text
    assert shown.next_button.text() == "Lancer la protection" and shown.next_button.isEnabled()
    assert list(Path(key.mount_point).iterdir()) == []  # nothing written yet
    shown.next_button.click()
    assert len(answers.asked) == 1
    assert shown.step == 4 and shown.outcome is not None and shown.outcome.done
    assert shown.result_text.text().startswith("C'est fait : votre dossier est protégé.")
    assert "2 fichiers copiés vers la clé" in shown.result_text.text()
    assert shown.progress_text.text() == "2 fichiers sur 2"
    assert shown.cancel_button.text() == "Fermer" and shown.next_button.isHidden()
    assert done == [True]
    copy = Path(key.mount_point) / "SyncForge Backups" / "Documents" / "lettre.txt"
    assert copy.read_text(encoding="utf-8") == "bonjour"


def test_a_refused_confirmation_writes_nothing(
    qapp: QApplication, lab: Session, tmp_path: Path, documents: Path
) -> None:
    key = drive(tmp_path / "D")
    shown = assistant(lab, tmp_path, FakeProbe(key), documents, Answers(yes=False))
    to_simulation(shown)
    shown.next_button.click()
    assert shown.step == 3 and shown.outcome is None
    assert list(Path(key.mount_point).iterdir()) == []


def test_back_keeps_the_choices(
    qapp: QApplication, lab: Session, tmp_path: Path, documents: Path
) -> None:
    key = drive(tmp_path / "D")
    shown = assistant(lab, tmp_path, FakeProbe(key), documents, Answers())
    to_simulation(shown, SetPolicy.MIRROR)
    assert "Miroir" in shown.simulation_text.text()
    shown.back_button.click()
    assert shown.step == 2 and shown.policy is SetPolicy.MIRROR
    shown.back_button.click()
    shown.back_button.click()
    assert shown.step == 0 and shown.folder_list.item(0).text() == str(documents)


def test_drives_that_cannot_be_used_cannot_be_chosen(
    qapp: QApplication, lab: Session, tmp_path: Path, documents: Path
) -> None:
    fixed = drive(tmp_path / "C", label="SYSTEME", kind=DriveType.FIXED)
    locked = drive(tmp_path / "E", label="LOCK", read_only=True)
    shown = assistant(lab, tmp_path, FakeProbe(fixed, locked), documents, Answers())
    shown.folder_button.click()
    shown.next_button.click()
    assert shown.drive_list.count() == 2
    assert "pas une clé amovible" in shown.drive_list.item(0).text()
    assert "protégée en écriture" in shown.drive_list.item(1).text()
    for row in range(2):
        flags = shown.drive_list.item(row).flags()
        assert not flags & Qt.ItemFlag.ItemIsSelectable and not flags & Qt.ItemFlag.ItemIsEnabled
    assert shown.drive is None and not shown.next_button.isEnabled()
    assert "Aucune clé utilisable" in shown.drives_note.text()


def test_a_folder_already_protected_that_way_is_refused(
    qapp: QApplication, lab: Session, tmp_path: Path, documents: Path
) -> None:
    key = drive(tmp_path / "D")
    probe = FakeProbe(key)
    first = assistant(lab, tmp_path, probe, documents, Answers())
    to_simulation(first)
    first.next_button.click()
    again = assistant(lab, tmp_path, probe, documents, Answers())
    to_simulation(again)
    assert "déjà protégé" in again.problem.text() and not again.next_button.isEnabled()


def test_a_missing_folder_is_refused_at_the_first_step(
    qapp: QApplication, lab: Session, tmp_path: Path
) -> None:
    shown = assistant(lab, tmp_path, FakeProbe(), tmp_path / "parti", Answers())
    shown.folder_button.click()
    shown.next_button.click()
    assert shown.step == 0 and "n'existe pas" in shown.problem.text()


def test_not_enough_space_cannot_be_launched(
    qapp: QApplication,
    lab: Session,
    tmp_path: Path,
    documents: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from syncforge.infrastructure.platform.common.local_volume import LocalVolumeAdapter

    monkeypatch.setattr(LocalVolumeAdapter, "free_bytes", property(lambda _: 1000))
    key = drive(tmp_path / "D")
    shown = assistant(lab, tmp_path, FakeProbe(key), documents, Answers())
    to_simulation(shown)
    assert "pas assez" in shown.simulation_text.text()
    assert not shown.next_button.isEnabled()
    assert "rien ne sera lancé" in shown.problem.text()


def test_the_window_stays_open_during_the_copy_and_can_stop_it(
    qapp: QApplication, lab: Session, tmp_path: Path, documents: Path
) -> None:
    key = drive(tmp_path / "D")
    later = Later()
    shown = assistant(lab, tmp_path, FakeProbe(key), documents, Answers(), run=later)
    shown.folder_button.click()
    shown.next_button.click()
    shown.next_button.click()
    shown.next_button.click()
    later.finish()  # the simulation
    shown.next_button.click()
    shown.show()
    assert shown.running and not shown.stop_button.isHidden()
    assert not shown.cancel_button.isEnabled()
    shown.reject()
    assert shown.isVisible() and "copie est en cours" in shown.problem.text()
    shown.stop_button.click()
    assert "Arrêt demandé" in shown.progress_text.text()
    later.finish()  # the copy, which sees the stop request at once
    assert not shown.running and shown.outcome is not None
    assert shown.outcome.started[0].status == "cancelled"
    assert shown.result_text.text().startswith("Copie arrêtée à votre demande.")
    shown.reject()
    assert not shown.isVisible()


def test_several_folders_at_once(
    qapp: QApplication, lab: Session, tmp_path: Path, documents: Path
) -> None:
    photos, others = tmp_path / "A" / "Photos", tmp_path / "B" / "Photos"
    for folder, text in ((photos, "mer"), (others, "montagne")):
        folder.mkdir(parents=True)
        (folder / "vue.txt").write_text(text, encoding="utf-8")
    key = drive(tmp_path / "D")
    picked = iter([documents, photos, photos, others, tmp_path])
    answers = Answers()
    service = FirstRun(
        tmp_path / "lab.sqlite3", FakeProbe(key), pc_store=tmp_path / "s", clock=lambda: lab.now
    )
    shown = Assistant(
        service, immediately, lambda: lab.now, chooser=lambda _: next(picked), confirm=answers
    )
    assert not shown.remove_button.isEnabled()
    shown.folder_button.click()
    shown.folder_button.click()
    shown.folder_button.click()  # the same again
    assert shown.folder_list.count() == 2 and "déjà dans la liste" in shown.problem.text()
    shown.folder_button.click()
    shown.folder_button.click()  # the folder that holds all the others
    shown.next_button.click()
    assert shown.step == 0 and "retirez l'un des deux" in shown.problem.text()
    shown.remove_button.click()
    assert shown.folder_list.count() == 3
    shown.next_button.click()
    shown.next_button.click()
    shown.next_button.click()
    text = shown.simulation_text.text()
    assert "3 dossiers" in text and "« Photos (2) »" in text
    assert "En tout, à copier vers la clé : 4 fichiers" in text
    shown.next_button.click()
    assert "« Photos (2) »" in answers.asked[0]
    assert shown.outcome is not None and shown.outcome.done
    assert shown.result_text.text().startswith("C'est fait : vos 3 dossiers sont protégés.")
    assert shown.progress_text.text() == "4 fichiers sur 4"
    copies = Path(key.mount_point) / "SyncForge Backups"
    assert (copies / "Photos" / "vue.txt").read_text(encoding="utf-8") == "mer"
    assert (copies / "Photos (2)" / "vue.txt").read_text(encoding="utf-8") == "montagne"


def test_an_external_disk_is_shown_as_not_supported_yet(
    qapp: QApplication, lab: Session, tmp_path: Path, documents: Path
) -> None:
    disk = drive(tmp_path / "E", label="DISQUE", kind=DriveType.EXTERNAL)
    shown = assistant(lab, tmp_path, FakeProbe(disk), documents, Answers())
    shown.folder_button.click()
    shown.next_button.click()
    assert "pas encore pris en charge" in shown.drive_list.item(0).text()
    assert shown.drive is None and not shown.next_button.isEnabled()
