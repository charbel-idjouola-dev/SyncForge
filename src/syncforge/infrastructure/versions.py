"""The versions of one file, and what can be done with one (milestone 09 n, D09-h).

Nothing is ever written on the drive. "Ouvrir une copie" and "Exporter" copy a
version from the drive to the computer (a temporary folder, or where the person
chooses, never over an existing file), checking its fingerprint on the way: a damaged
copy is refused and nothing is left behind. Protecting a version (D03.5) only changes
the catalog. The drive must be recognised with certainty to read a version.
"""

import hashlib
import os
import shutil
import sqlite3
from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import syncforge
from syncforge.application.errors import SyncForgeError
from syncforge.application.ports.volumes import VolumeProbe
from syncforge.application.reports import DecisionKind
from syncforge.application.versions import (
    TEXT_AT_MOST,
    Comparison,
    FileHistory,
    VersionLine,
    VersionState,
    as_text,
    compare,
    newest_first,
    order,
)
from syncforge.domain.enums import SetPolicy
from syncforge.domain.identifiers import FileVersionId
from syncforge.domain.paths import make_relative_path
from syncforge.infrastructure.catalog.backups import SqliteBackupCatalog
from syncforge.infrastructure.catalog.database import from_micros, open_catalog
from syncforge.infrastructure.catalog.decision_log import SqliteDecisionLog
from syncforge.infrastructure.catalog.retention import SqliteRetentionCatalog
from syncforge.infrastructure.catalog.sync import SqliteSyncCatalog
from syncforge.infrastructure.catalog.volumes import SqliteVolumeRegistry
from syncforge.infrastructure.drives import connected_drives

_CHUNK = 1024 * 1024


class NotPossible(SyncForgeError):
    """Said to the person as it is."""


def _key(source: str) -> str:
    return os.path.normcase(os.path.normpath(source))


class Versions:
    def __init__(
        self,
        catalog_path: Path,
        probe: VolumeProbe,
        *,
        open_folder: Path,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._catalog_path = catalog_path
        self._probe = probe
        self._open_folder = open_folder
        self._clock = clock

    @contextmanager
    def _db(self) -> Generator[sqlite3.Connection]:
        db = open_catalog(self._catalog_path, application_version=syncforge.__version__)
        try:
            yield db
        finally:
            db.close()

    # ----- Reading ------------------------------------------------------------------

    def history(self, source: str, path: str) -> FileHistory:
        relative = make_relative_path(path)
        lines: list[VersionLine] = []
        with self._db() as db:
            labels = {r.volume_id: r.label for r in SqliteVolumeRegistry(db).all_records()}
            backups = SqliteBackupCatalog(db)
            for backup_set in backups.list_sets():
                if _key(backup_set.source_root) != _key(source):
                    continue
                tracked = backups.tracked_files(backup_set.id).get(relative)
                if tracked is None:
                    continue
                rows = db.execute(
                    "SELECT c.id, c.path, c.status, c.last_verified_at, c.retired_at,"
                    " v.id, v.size_bytes, v.sha256, v.created_at,"
                    " v.id = (SELECT l.id FROM file_versions l WHERE l.file_id = v.file_id"
                    "  ORDER BY l.created_at DESC, l.rowid DESC LIMIT 1),"
                    " p.version_id IS NOT NULL"
                    " FROM stored_copies c JOIN file_versions v ON v.id = c.version_id"
                    " LEFT JOIN protected_versions p ON p.version_id = v.id"
                    " WHERE v.file_id = ? AND c.volume_id = ?",
                    (str(tracked.file_id), str(backup_set.destination_volume_id)),
                ).fetchall()
                volume = backup_set.destination_volume_id
                for copy_id, copy_path, status, verified, retired, *version in rows:
                    _, size, sha, created, latest, protected = version
                    lines.append(
                        VersionLine(
                            key=f"copy:{copy_id}",
                            file=path,
                            protection=backup_set.name,
                            policy=backup_set.policy,
                            volume_id=volume,
                            drive_label=labels.get(volume, "?"),
                            path_on_drive=str(copy_path),
                            size_bytes=int(str(size)),
                            sha256=str(sha),
                            saved_at=from_micros(int(str(retired or created))),
                            current=bool(latest) and retired is None,
                            protected=bool(protected),
                            can_protect=True,
                            state=VersionState(str(status)),
                            last_verified_at=_moment(verified),
                            in_trash=retired is not None,
                        )
                    )
            sync = SqliteSyncCatalog(db)
            for pair in sync.list_pairs():
                if _key(pair.pc_root) != _key(source):
                    continue
                volume = pair.volume_id
                base = sync.base(pair.id).get(relative)
                if base is not None:
                    lines.append(
                        VersionLine(
                            key=f"sync:{pair.id}:{path}",
                            file=path,
                            protection=pair.name,
                            policy=SetPolicy.TWO_WAY,
                            volume_id=volume,
                            drive_label=labels.get(volume, "?"),
                            path_on_drive=str(pair.key_root / relative),
                            size_bytes=base.key_size_bytes,
                            sha256=base.sha256,
                            saved_at=sync.synced_at(pair.id)[relative],
                            current=True,
                            protected=False,
                            can_protect=False,
                            state=VersionState.SUSPECT
                            if base.key_suspect
                            else VersionState.AVAILABLE,
                        )
                    )
                for kept in sync.kept(pair.id):
                    if kept.path != relative:
                        continue
                    lines.append(
                        VersionLine(
                            key=f"kept:{kept.id}",
                            file=path,
                            protection=pair.name,
                            policy=SetPolicy.TWO_WAY,
                            volume_id=volume,
                            drive_label=labels.get(volume, "?"),
                            path_on_drive=str(kept.copy_path),
                            size_bytes=kept.size_bytes,
                            sha256=kept.sha256,
                            saved_at=kept.kept_at,
                            current=False,
                            protected=False,
                            can_protect=False,
                            state=VersionState.AVAILABLE,
                            in_trash=kept.kind == "trash",
                        )
                    )
        return FileHistory(source, path, newest_first(lines))

    # ----- Protecting (D03.5) ---------------------------------------------------------

    def set_protected(self, version: VersionLine, protected: bool) -> None:
        if not version.can_protect:
            raise NotPossible(
                "Seules les versions d'une sauvegarde ou d'un miroir peuvent être protégées."
            )
        with self._db() as db:
            version_id = _version_id(db, version)
            retention = SqliteRetentionCatalog(db)
            changed = (
                retention.protect(version_id, at=self._clock(), note=None)
                if protected
                else retention.unprotect(version_id)
            )
            if changed:
                SqliteDecisionLog(db).record(
                    DecisionKind.PROTECT if protected else DecisionKind.UNPROTECT,
                    version.protection,
                    at=self._clock(),
                    detail=version.file,
                    about_at=version.saved_at,
                )

    # ----- Reading a version from the drive ---------------------------------------------

    def _on_drive(self, version: VersionLine) -> Path:
        if not version.readable:
            raise NotPossible(
                "Cette copie a été trouvée abîmée ou absente lors d'une vérification :"
                " elle ne peut pas être lue."
            )
        with self._db() as db:
            connected, _ = connected_drives(SqliteVolumeRegistry(db), self._probe)
        here = connected.get(version.volume_id)
        if here is None:
            raise NotPossible(f"Branchez « {version.drive_label} » : la version est dessus.")
        if not here.certain:
            raise NotPossible(
                f"« {version.drive_label} » n'est pas reconnu avec certitude :"
                " SyncForge n'y lit rien."
            )
        real = Path(here.probed.mount_point) / version.path_on_drive
        if not real.is_file():
            raise NotPossible(
                "La copie n'est plus sur le support. Une vérification du support le confirmera."
            )
        return real

    def location(self, version: VersionLine) -> Path:
        """The folder of the drive holding the version (to show it in the Explorer)."""
        return self._on_drive(version).parent

    def _copy_out(self, version: VersionLine, target: Path) -> Path:
        """Copy and check the fingerprint; nothing is left if it does not match."""
        source = self._on_drive(version)
        if target.exists():
            raise NotPossible(f"{target} existe déjà : rien n'est remplacé.")
        target.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        try:
            with source.open("rb") as reading, target.open("xb") as writing:
                while chunk := reading.read(_CHUNK):
                    digest.update(chunk)
                    writing.write(chunk)
        except OSError as error:
            target.unlink(missing_ok=True)
            raise NotPossible(f"Copie impossible : {error.strerror or error}.") from error
        if digest.hexdigest() != version.sha256:
            target.unlink(missing_ok=True)
            raise NotPossible(
                "Cette copie est abîmée (son contenu ne correspond plus) : rien n'a été copié."
                " Lancez une vérification du support."
            )
        shutil.copystat(source, target, follow_symlinks=False)
        return target

    def open_copy(self, version: VersionLine, file_name: str) -> Path:
        """A copy of the version in SyncForge's folder for opened versions."""
        stem, suffix = _split(file_name)
        moment = version.saved_at.astimezone().strftime("%Y-%m-%d %Hh%M")
        folder = self._open_folder
        target = folder / f"{stem} (version du {moment}){suffix}"
        number = 2
        while target.exists():
            target = folder / f"{stem} (version du {moment}) {number}{suffix}"
            number += 1
        return self._copy_out(version, target)

    def export(self, version: VersionLine, target: Path) -> Path:
        with self._db() as db:
            connected, _ = connected_drives(SqliteVolumeRegistry(db), self._probe)
        here = connected.get(version.volume_id)
        if here is not None:
            drive = Path(here.probed.mount_point).resolve()
            if target.resolve().is_relative_to(drive):
                raise NotPossible("Choisissez un dossier de l'ordinateur, pas le support.")
        return self._copy_out(version, target)

    def compare(self, a: VersionLine, b: VersionLine) -> Comparison:
        older, newer = order(a, b)
        if older.sha256 == newer.sha256:
            return compare(older, newer, None, None)
        texts = [self._text(v) if v.size_bytes <= TEXT_AT_MOST else None for v in (older, newer)]
        return compare(older, newer, texts[0], texts[1])

    def _text(self, version: VersionLine) -> str | None:
        data = self._on_drive(version).read_bytes()
        if hashlib.sha256(data).hexdigest() != version.sha256:
            raise NotPossible("Une des deux copies est abîmée : comparaison impossible.")
        return as_text(data)


def _version_id(db: sqlite3.Connection, version: VersionLine) -> FileVersionId:
    kind, _, copy_id = version.key.partition(":")
    row = db.execute("SELECT version_id FROM stored_copies WHERE id = ?", (copy_id,)).fetchone()
    if kind != "copy" or row is None:
        raise NotPossible("Cette version n'est plus dans le catalogue.")
    return FileVersionId(UUID(str(row[0])))


def _moment(value: object) -> datetime | None:
    return None if value is None else from_micros(int(str(value)))


def _split(name: str) -> tuple[str, str]:
    path = Path(name)
    return path.stem, path.suffix
