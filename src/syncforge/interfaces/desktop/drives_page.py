"""Supports page: each drive in detail (UI-08, UI-09). Reads only."""

from collections.abc import Callable
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from syncforge.application.drives import Connection, DriveDetail, DrivesView
from syncforge.domain.enums import SpaceLevel
from syncforge.interfaces.desktop import texts
from syncforge.interfaces.desktop.widgets import card, clear, label

PROBLEMS_SHOWN = 10


class DrivesPage(QScrollArea):
    def __init__(
        self,
        load: Callable[[], DrivesView],
        clock: Callable[[], datetime],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._load = load
        self._clock = clock
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        self.setWidget(body)
        outer = QVBoxLayout(body)
        outer.setContentsMargins(36, 28, 36, 28)
        outer.setSpacing(18)
        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.addWidget(label("Supports", "title"))
        titles.addWidget(label("Clés USB et disques qui reçoivent vos copies", "muted"))
        header.addLayout(titles, 1)
        self.refresh_button = QPushButton("Actualiser")
        self.refresh_button.setObjectName("secondary")
        self.refresh_button.setToolTip("Relire le catalogue et les supports branchés")
        self.refresh_button.clicked.connect(self.refresh)
        header.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignBottom)
        outer.addLayout(header)
        self.cards = QVBoxLayout()
        self.cards.setSpacing(16)
        outer.addLayout(self.cards)
        outer.addStretch(1)
        self.view: DrivesView | None = None

    def refresh(self) -> None:
        view = self._load()
        now = self._clock()
        self.view = view
        clear(self.cards)
        for detail in view.drives:
            self.cards.addWidget(self._drive(detail, now))
        if not view.drives:
            self.cards.addWidget(
                card(
                    label("Aucun support préparé", "section"),
                    label(
                        "Un support apparaît ici dès qu'il a été préparé pour SyncForge.",
                        "muted",
                        wrap=True,
                    ),
                )
            )
        if view.others:
            lines = [label("Autres supports branchés", "section")]
            for other in view.others:
                size = (
                    "" if other.capacity_bytes is None else f" · {texts.size(other.capacity_bytes)}"
                )
                name = f" « {other.label} »" if other.label else ""
                lines.append(
                    label(
                        f"{other.mount_point}{name}{size} : pas préparé pour SyncForge",
                        "muted",
                        wrap=True,
                    )
                )
            self.cards.addWidget(card(*lines))

    def _drive(self, detail: DriveDetail, now: datetime) -> QWidget:
        record = detail.record
        parts: list[QWidget | QHBoxLayout | QGridLayout] = []
        top = QHBoxLayout()
        top.addWidget(label(f"« {record.label} »", "title"), 1)
        place = texts.connection_place(
            record.mount_point, recognised=record.connection is Connection.RECOGNISED
        )
        style = {
            Connection.RECOGNISED: "good",
            Connection.UNCERTAIN: "warning",
            Connection.AWAY: "muted",
        }[record.connection]
        top.addWidget(label(place[0].upper() + place[1:], style), 0, Qt.AlignmentFlag.AlignVCenter)
        parts.append(top)
        note = texts.CONNECTION_NOTE[record.connection.value]
        if note:
            parts.append(label(note, style if style == "warning" else "muted", wrap=True))

        if detail.used_bytes is not None and record.capacity_bytes:
            ratio = detail.used_bytes / record.capacity_bytes
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setValue(round(ratio * 1000))
            bar.setTextVisible(False)
            bar.setAccessibleName(f"Espace utilisé : {round(ratio * 100)} %")
            bar.setProperty("level", "normal" if detail.space is None else detail.space.value)
            space = (
                f"{texts.size(detail.used_bytes)} utilisés sur {texts.size(record.capacity_bytes)}"
                f" · {round(ratio * 100)} %"
            )
            if detail.space not in (None, SpaceLevel.NORMAL):
                space += f" · {texts.SPACE[detail.space]}"
            parts += [label(space, wrap=True), bar, label(texts.THRESHOLDS, "muted", wrap=True)]
        elif record.connection is Connection.AWAY:
            seen = (
                "jamais vu depuis sa préparation"
                if record.last_seen_at is None
                else f"vu pour la dernière fois {texts.moment(record.last_seen_at, now)}"
            )
            parts.append(
                label(f"Espace inconnu tant qu'il est débranché · {seen}", "muted", wrap=True)
            )

        facts = QGridLayout()
        facts.setHorizontalSpacing(24)
        facts.setVerticalSpacing(10)
        check = record.last_check
        rows = [
            ("Système de fichiers", texts.file_system(record.file_system, detail.max_file_bytes)),
            (
                "Dernière vérification",
                "jamais vérifié"
                if check is None
                else texts.check_summary(
                    check.at, check.verified, check.damaged, check.missing, now
                ),
            ),
            (
                "Vérification automatique",
                "non" if record.check_every is None else texts.period(record.check_every),
            ),
            ("Préparé pour SyncForge", texts.moment(record.enrolled_at, now)),
        ]
        for index, (name, value) in enumerate(rows):
            cell = QVBoxLayout()
            cell.setSpacing(2)
            cell.addWidget(label(name, "muted"))
            cell.addWidget(label(value, wrap=True))
            facts.addLayout(cell, index // 2, index % 2)
        facts.setColumnStretch(0, 1)
        facts.setColumnStretch(1, 1)
        parts.append(facts)

        parts.append(label("Contenu", "section"))
        for content in detail.contents:
            line = QHBoxLayout()
            line.addWidget(
                label(f"{content.folder.name} · {texts.POLICY[content.folder.policy]}", wrap=True),
                1,
            )
            line.addWidget(
                label(
                    f"{texts.plural(content.files, 'fichier')} · {texts.size(content.bytes)}",
                    "muted",
                )
            )
            parts.append(line)
        if not detail.contents:
            parts.append(label("Aucun dossier suivi sur ce support.", "muted"))
        old = QHBoxLayout()
        old.addWidget(label("Anciennes versions et fichiers mis de côté", wrap=True), 1)
        kept = texts.plural(detail.old_versions, "copie")
        old.addWidget(
            label(
                f"{kept} · {texts.size(detail.old_bytes)}" if detail.old_versions else "aucune",
                "muted",
            )
        )
        parts.append(old)
        if detail.protected_versions:
            parts.append(
                label(
                    texts.plural(
                        detail.protected_versions, "version protégée", "versions protégées"
                    )
                    + " : jamais supprimées par un nettoyage",
                    "muted",
                    wrap=True,
                )
            )

        parts.append(label("Nettoyage", "section"))
        if detail.cleanup_copies:
            parts.append(
                label(
                    "Les règles de conservation permettent de supprimer "
                    + texts.plural(detail.cleanup_copies, "ancienne version", "anciennes versions")
                    + f" ({texts.size(detail.cleanup_bytes)})."
                    " Les versions actuelles et protégées ne sont jamais supprimées."
                    " Rien n'est supprimé depuis cette page.",
                    wrap=True,
                )
            )
        else:
            parts.append(
                label(
                    "Rien à nettoyer : les règles gardent toutes les versions.", "muted", wrap=True
                )
            )

        if record.problems:
            count = len(record.problems)
            parts.append(
                label(
                    texts.plural(
                        count, "copie abîmée ou manquante", "copies abîmées ou manquantes"
                    ),
                    "warning",
                )
            )
            for path, status in record.problems[:PROBLEMS_SHOWN]:
                parts.append(
                    label(f"{path} : {texts.PROBLEM.get(status, status)}", "muted", wrap=True)
                )
            if count > PROBLEMS_SHOWN:
                parts.append(label(f"… et {count - PROBLEMS_SHOWN} autres", "muted"))
            parts.append(
                label(
                    "Elles ne servent plus. La prochaine sauvegarde recopie les fichiers encore"
                    " présents sur l'ordinateur.",
                    "muted",
                    wrap=True,
                )
            )
        return card(*parts)
