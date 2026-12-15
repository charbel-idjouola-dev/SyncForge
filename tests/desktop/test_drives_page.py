"""The Supports page, without a screen."""

from datetime import UTC, datetime, timedelta

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from syncforge.application.drives import (
    Connection,
    DriveDetail,
    DriveRecord,
    DrivesView,
    FolderContent,
    FolderOnDrive,
    LastCheck,
    OtherDrive,
)
from syncforge.domain.enums import SetPolicy, SpaceLevel
from syncforge.domain.identifiers import new_volume_id
from syncforge.domain.paths import make_relative_path
from syncforge.domain.volumes import FAT32_MAX_FILE_BYTES
from syncforge.interfaces.desktop import texts
from syncforge.interfaces.desktop.drives_page import DrivesPage

VOLUME = new_volume_id()
pytestmark = pytest.mark.desktop
NOW = datetime.now(UTC)
GB = 1024**3


def record(**changes: object) -> DriveRecord:
    values: dict[str, object] = {
        "volume_id": VOLUME,
        "label": "KEY",
        "connection": Connection.RECOGNISED,
        "mount_point": "D:\\",
        "file_system": "FAT32",
        "capacity_bytes": 4 * GB,
        "free_bytes": 3 * GB,
        "enrolled_at": NOW - timedelta(days=30),
        "last_seen_at": NOW,
        "last_check": LastCheck(NOW - timedelta(days=1), 1284, 0, 0),
        "check_every": timedelta(days=7),
        "problems": (),
    }
    values.update(changes)
    return DriveRecord(**values)  # type: ignore[arg-type]


def detail(drive: DriveRecord, **changes: object) -> DriveDetail:
    values: dict[str, object] = {
        "record": drive,
        "space": SpaceLevel.NORMAL,
        "used_bytes": GB,
        "contents": (
            FolderContent(
                FolderOnDrive("Docs", SetPolicy.VERSIONED, make_relative_path("B/Docs")), 412, GB
            ),
        ),
        "old_versions": 46,
        "old_bytes": GB // 2,
        "protected_versions": 2,
        "cleanup_copies": 31,
        "cleanup_bytes": GB // 4,
        "max_file_bytes": FAT32_MAX_FILE_BYTES,
    }
    values.update(changes)
    return DriveDetail(**values)  # type: ignore[arg-type]


def shown(view: DrivesView) -> list[str]:
    page = DrivesPage(lambda: view, lambda: NOW)
    page.refresh()
    return [child.text() for child in page.findChildren(QLabel)]


def test_a_recognised_drive(qapp: QApplication) -> None:
    text = shown(DrivesView((detail(record()),), ()))
    assert "« KEY »" in text
    assert "Branché en D:\\" in text
    assert "Reconnu avec certitude : SyncForge peut y copier." in text
    assert "1,0 Go utilisés sur 4,0 Go · 25 %" in text
    assert texts.THRESHOLDS in text
    assert "FAT32 (4 Go au plus par fichier)" in text
    assert any("1\u202f284 copies relues, aucune abîmée" in t for t in text)
    assert "chaque semaine" in text
    assert "Docs · Sauvegarde" in text and "412 fichiers · 1,0 Go" in text
    assert "46 copies · 512,0 Mo" in text
    assert any(t.startswith("Les règles de conservation permettent de supprimer 31") for t in text)
    assert any("Rien n'est supprimé depuis cette page" in t for t in text)


def test_an_uncertain_drive_is_never_called_recognised(qapp: QApplication) -> None:
    drive = record(connection=Connection.UNCERTAIN, mount_point="E:\\")
    text = shown(DrivesView((detail(drive),), ()))
    assert "Branché en E:\\, identité pas certaine" in text
    assert any("il n'y écrit rien" in t for t in text)
    assert "Reconnu avec certitude : SyncForge peut y copier." not in text


def test_an_away_drive_with_damaged_copies(qapp: QApplication) -> None:
    drive = record(
        connection=Connection.AWAY,
        mount_point=None,
        free_bytes=None,
        last_check=None,
        check_every=None,
        problems=tuple((f"M/f{i}.jpg", "suspect" if i else "missing") for i in range(12)),
    )
    view = DrivesView(
        (detail(drive, space=None, used_bytes=None, cleanup_copies=0, old_versions=0),),
        (OtherDrive("F:\\", "PHOTOS", 16 * 10**9),),
    )
    text = shown(view)
    assert "Débranché" in text
    assert any(t.startswith("Espace inconnu tant qu'il est débranché") for t in text)
    assert "jamais vérifié" in text and "non" in text
    assert "Rien à nettoyer : les règles gardent toutes les versions." in text
    assert "12 copies abîmées ou manquantes" in text
    assert "M/f0.jpg : manquante" in text and "M/f1.jpg : abîmée" in text
    assert "M/f11.jpg : abîmée" not in text and "… et 2 autres" in text
    assert "F:\\ « PHOTOS » · 14,9 Go : pas préparé pour SyncForge" in text


def test_no_drive_yet(qapp: QApplication) -> None:
    assert "Aucun support préparé" in shown(DrivesView((), ()))


def test_without_actions_the_page_only_reads(qapp: QApplication) -> None:
    page = DrivesPage(lambda: DrivesView((detail(record()),), ()), lambda: NOW)
    page.refresh()
    texts_shown = {b.text() for b in page.findChildren(QPushButton)}
    assert texts_shown == {"Actualiser", "Arrêter après le fichier en cours", "Masquer"}
    assert not page.check_buttons and not page.check_boxes
