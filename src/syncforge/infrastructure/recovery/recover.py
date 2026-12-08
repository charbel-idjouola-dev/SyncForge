#!/usr/bin/env python3
"""SyncForge stand-alone recovery tool.

Copied by SyncForge into ``.syncforge/recovery/`` of every backup drive, next to
``recovery-manifest.json``. It needs Python 3.11 or later and nothing else: no
SyncForge, no catalog. It never writes on the drive and never overwrites a file.

    python recover.py list
    python recover.py verify
    python recover.py extract "<name>" <folder> [--at YYYY-MM-DD] [--with-deleted]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

BLOCK = 1024 * 1024
HERE = Path(__file__).resolve().parent
DRIVE = HERE.parent.parent


def load(manifest: Path) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(manifest.read_text(encoding="utf-8"))
    if document.get("format") != "syncforge-recovery":
        raise SystemExit("This is not a SyncForge recovery manifest.")
    if int(document.get("format_version", 0)) > 2:
        raise SystemExit("This manifest is newer than this tool: use the tool next to it.")
    return document


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(BLOCK):
            digest.update(block)
    return digest.hexdigest()


def on_drive(drive: Path, copy: dict[str, Any]) -> Path:
    return drive.joinpath(*str(copy["copy"]).split("/"))


def edited(path: Path, copy: dict[str, Any]) -> bool:
    """A two-way file edited on the drive since the last synchronisation (its time
    changed): its content is newer than the manifest, not damaged."""
    recorded = copy.get("mtime_ns")
    return recorded is not None and path.stat().st_mtime_ns != recorded


def find_set(document: dict[str, Any], name: str) -> dict[str, Any]:
    for backup in document["sets"]:
        if backup["name"] == name:
            return dict(backup)
    names = ", ".join(repr(s["name"]) for s in document["sets"]) or "none"
    raise SystemExit(f"No backup named {name!r} on this drive (backups: {names}).")


def command_list(document: dict[str, Any], out: Any) -> int:
    print(f"Drive {document['volume_id']}, manifest of {document['generated_at']}", file=out)
    for backup in document["sets"]:
        files = backup["files"]
        present = sum(1 for f in files if f["present"])
        copies = sum(len(f["copies"]) for f in files)
        print(
            f"  {backup['name']!r} ({backup['policy']}) from {backup['source_root']}:"
            f" {present} files, {len(files) - present} deleted, {copies} copies",
            file=out,
        )
    return 0


def command_verify(document: dict[str, Any], drive: Path, out: Any) -> int:
    good = bad = missing = changed = 0
    for backup in document["sets"]:
        for entry in backup["files"]:
            for copy in entry["copies"]:
                path = on_drive(drive, copy)
                if not path.is_file():
                    missing += 1
                    print(f"  MISSING  {copy['copy']}", file=out)
                elif edited(path, copy):
                    changed += 1
                    print(f"  EDITED   {copy['copy']} (changed on the drive since)", file=out)
                elif path.stat().st_size != copy["size"] or sha256(path) != copy["sha256"]:
                    bad += 1
                    print(f"  DAMAGED  {copy['copy']}", file=out)
                else:
                    good += 1
    note = f", {changed} edited since the last synchronisation" if changed else ""
    print(f"{good} copies verified, {bad} damaged, {missing} missing{note}.", file=out)
    return 0 if bad == missing == 0 else 1


def choose(entry: dict[str, Any], at: datetime | None, with_deleted: bool) -> dict[str, Any] | None:
    copies: list[dict[str, Any]] = list(entry["copies"])
    if at is not None:
        before = [c for c in copies if datetime.fromisoformat(c["at"]) <= at]
        if not before:
            return None
        if not entry["present"] and not with_deleted:
            return None
        return max(before, key=lambda c: c["at"])
    current = [c for c in copies if c["kind"] == "current"]
    if current and (entry["present"] or with_deleted):
        return current[-1]
    if with_deleted and copies:
        return copies[-1]
    return None


def command_extract(
    document: dict[str, Any],
    drive: Path,
    name: str,
    target: Path,
    at: datetime | None,
    with_deleted: bool,
    out: Any,
) -> int:
    backup = find_set(document, name)
    target = target.resolve()
    if target == drive.resolve() or drive.resolve() in target.parents:
        raise SystemExit("Choose a folder outside this drive: the tool never writes on it.")
    target.mkdir(parents=True, exist_ok=True)
    done = skipped = failed = 0
    for entry in backup["files"]:
        copy = choose(entry, at, with_deleted)
        if copy is None:
            continue
        source = on_drive(drive, copy)
        destination = target.joinpath(*str(entry["path"]).split("/"))
        if destination.exists():
            skipped += 1
            print(f"  EXISTS   {entry['path']} (left as it is)", file=out)
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + ".recover-part")
        digest = hashlib.sha256()
        try:
            with source.open("rb") as reader, temporary.open("wb") as writer:
                while block := reader.read(BLOCK):
                    digest.update(block)
                    writer.write(block)
            expected = digest.hexdigest() if edited(source, copy) else copy["sha256"]
            if digest.hexdigest() != expected or sha256(temporary) != expected:
                raise OSError("SHA-256 differs from the manifest")
            temporary.replace(destination)
            done += 1
        except OSError as error:
            failed += 1
            temporary.unlink(missing_ok=True)
            print(f"  FAILED   {entry['path']}: {error}", file=out)
    print(
        f"{done} files extracted and verified, {skipped} left as they were, {failed} failed.",
        file=out,
    )
    return 0 if failed == 0 else 1


def main(argv: list[str] | None = None, *, drive: Path = DRIVE, out: Any = None) -> int:
    out = out or sys.stdout
    parser = argparse.ArgumentParser(prog="recover.py", description="SyncForge recovery tool.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="backups and mirrors on this drive")
    commands.add_parser("verify", help="check every copy against its SHA-256")
    extract = commands.add_parser("extract", help="copy one backup into a folder, verified")
    extract.add_argument("name")
    extract.add_argument("folder")
    extract.add_argument("--at", help="state at this day (YYYY-MM-DD, UTC)")
    extract.add_argument(
        "--with-deleted", action="store_true", help="include files a mirror sent to its trash"
    )
    args = parser.parse_args(argv)
    document = load(drive / ".syncforge" / "recovery" / "recovery-manifest.json")
    if args.command == "list":
        return command_list(document, out)
    if args.command == "verify":
        return command_verify(document, drive, out)
    at = None
    if args.at:
        day = date.fromisoformat(args.at)
        at = datetime.combine(day, time(0), tzinfo=UTC) + timedelta(days=1)
        at -= timedelta(microseconds=1)
    return command_extract(
        document, drive, args.name, Path(args.folder), at, args.with_deleted, out
    )


if __name__ == "__main__":
    raise SystemExit(main())
