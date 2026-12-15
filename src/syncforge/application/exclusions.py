"""Exclusion rules of a backup or a mirror (milestone 09 i, UI-05).

A rule is either a name pattern or a path:

- a name or a pattern (``*.tmp``, ``Thumbs.db``, ``node_modules``) excludes every file
  or folder of that name, anywhere in the protected folder;
- a path with a ``/`` (``Brouillons/Anciens``) excludes that sub-folder or file of the
  protected folder, and everything inside.

Matching ignores the case, as Windows does. An excluded file is no longer copied; a
copy made before stays on the drive, restorable, and is never proposed for deletion.
"""

from collections.abc import Iterable
from fnmatch import fnmatchcase

from syncforge.application.errors import SyncForgeError
from syncforge.domain.paths import RelativePath

MAX_RULE_LENGTH = 260

SUGGESTIONS: dict[str, tuple[str, ...]] = {
    "Fichiers temporaires": ("*.tmp", "*.temp"),
    "Aperçus et réglages de dossier de Windows": ("Thumbs.db", "desktop.ini"),
    "Fichiers ouverts d'Office (~$…)": ("~$*",),
}


class InvalidRule(SyncForgeError):
    pass


def normalise(text: str) -> str:
    """The rule as stored: ``/`` as separator, no leading or trailing ``/``."""
    rule = text.strip().replace("\\", "/").strip("/")
    while "//" in rule:
        rule = rule.replace("//", "/")
    if not rule:
        raise InvalidRule("Écrivez un nom, un modèle (*.tmp) ou un chemin de sous-dossier.")
    if len(rule) > MAX_RULE_LENGTH:
        raise InvalidRule("Cette règle est trop longue.")
    parts = rule.split("/")
    if any(part in (".", "..") for part in parts) or ":" in rule:
        raise InvalidRule(
            "Écrivez un chemin à l'intérieur du dossier protégé (sans « .. » ni lecteur)."
        )
    if all(part.strip("*") == "" for part in parts):
        raise InvalidRule("Cette règle exclurait tout le dossier : elle est refusée.")
    return rule


def _match(rule: str, path: RelativePath) -> bool:
    parts = [part.casefold() for part in path.parts]
    if "/" in rule:
        pattern = rule.casefold().split("/")
        if len(parts) < len(pattern):
            return False
        return all(fnmatchcase(part, p) for part, p in zip(parts, pattern, strict=False))
    return any(fnmatchcase(part, rule.casefold()) for part in parts)


def is_excluded_by(rules: Iterable[str], path: RelativePath) -> bool:
    """True when a rule excludes ``path`` (relative to the protected folder)."""
    return any(_match(rule, path) for rule in rules)


def describe(rule: str) -> str:
    """How the rule reads in French."""
    if "/" in rule:
        return f"le sous-dossier ou fichier « {rule} » et tout ce qu'il contient"
    if any(c in rule for c in "*?["):
        return f"les fichiers et dossiers dont le nom est de la forme « {rule} », partout"
    return f"tout fichier ou dossier nommé « {rule} », partout"
