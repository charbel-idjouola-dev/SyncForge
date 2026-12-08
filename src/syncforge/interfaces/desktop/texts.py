"""French wording of the desktop application.

English comes with the translation milestone (D09.8): every visible sentence is
built here so that it can be translated in one place.
"""

from datetime import datetime, timedelta

from syncforge.application.overview import AttentionItem, AttentionKind, FolderFacts, Protection
from syncforge.domain.enums import SetPolicy, SpaceLevel

MONTHS = (
    "janv.", "févr.", "mars", "avr.", "mai", "juin",
    "juil.", "août", "sept.", "oct.", "nov.", "déc.",
)  # fmt: skip

POLICY = {
    SetPolicy.VERSIONED: "Sauvegarde",
    SetPolicy.MIRROR: "Miroir",
    SetPolicy.TWO_WAY: "Deux sens",
}

HEADLINE = {
    Protection.NOTHING: "Rien n'est encore protégé",
    Protection.PROTECTED: "Vos fichiers sont protégés",
    Protection.ATTENTION: "Des points demandent votre attention",
}

SPACE = {
    SpaceLevel.NORMAL: "",
    SpaceLevel.INFORMATION: "Espace à suivre",
    SpaceLevel.WARNING: "Espace à surveiller",
    SpaceLevel.CRITICAL: "Presque plein",
}


def number(count: int) -> str:
    """``1 284``: thousands separated by a narrow no-break space, as in French."""
    return f"{count:,}".replace(",", "\u202f")


def plural(count: int, word: str, many: str | None = None) -> str:
    return f"{number(count)} {word if count < 2 else (many or word + 's')}"


def moment(at: datetime, now: datetime) -> str:
    """``aujourd'hui à 14:02``, ``hier à 09:40`` or ``5 déc. 2026 à 09:40``, local time."""
    local, today = at.astimezone(), now.astimezone().date()
    clock = f"{local:%H:%M}"
    if local.date() == today:
        return f"aujourd'hui à {clock}"
    if local.date() == today - timedelta(days=1):
        return f"hier à {clock}"
    if local.date() == today + timedelta(days=1):
        return f"demain à {clock}"
    return f"{local.day} {MONTHS[local.month - 1]} {local.year} à {clock}"


def period(every: timedelta) -> str:
    hours = int(every.total_seconds()) // 3600
    if hours % 24:
        return "toutes les heures" if hours == 1 else f"toutes les {hours} heures"
    days = hours // 24
    if days == 1:
        return "chaque jour"
    if days == 7:
        return "chaque semaine"
    return f"tous les {days} jours"


def size(count: int) -> str:
    value = float(count)
    for unit in ("octets", "Ko", "Mo", "Go"):
        if value < 1024 or unit == "Go":
            if unit == "octets":
                return f"{int(value)} octets"
            return f"{value:.1f} {unit}".replace(".", ",")
        value /= 1024
    raise AssertionError("unreachable")


def folder_state(folder: FolderFacts, now: datetime) -> str:
    if folder.last_done_at is None:
        return "Jamais fait"
    when = moment(folder.last_done_at, now)
    if folder.policy is SetPolicy.TWO_WAY:
        return f"Dernier fichier synchronisé {when}"
    verb = "Miroir mis à jour" if folder.policy is SetPolicy.MIRROR else "Sauvegardé"
    return f"{verb} {when}"


def attention(item: AttentionItem) -> str:
    match item.kind:
        case AttentionKind.CONFLICT:
            return f"{plural(item.count, 'conflit')} à trancher dans « {item.subject} »"
        case AttentionKind.NEVER_DONE:
            return f"« {item.subject} » n'a encore jamais été copié"
        case AttentionKind.LAST_RUN_FAILED:
            return f"Le dernier passage de « {item.subject} » ne s'est pas bien terminé"
        case AttentionKind.DAMAGED_COPIES:
            copies = plural(item.count, "copie abîmée ou manquante", "copies abîmées ou manquantes")
            return f"{copies} sur « {item.subject} »"
        case AttentionKind.SPACE:
            return f"Le support « {item.subject} » se remplit"


def connection_place(mount_point: str | None, *, recognised: bool) -> str:
    if mount_point is None:
        return "débranché"
    if recognised:
        return f"branché en {mount_point}"
    return f"branché en {mount_point}, identité pas certaine"


THRESHOLDS = "Seuils : 70 % à suivre · 85 % à surveiller · 95 % presque plein"

CONNECTION_NOTE = {
    "recognised": "Reconnu avec certitude : SyncForge peut y copier.",
    "uncertain": (
        "SyncForge n'est pas certain que ce soit bien ce support : il n'y écrit rien"
        " tant que ce n'est pas réglé."
    ),
    "away": "",
}


def file_system(name: str | None, max_file_bytes: int | None) -> str:
    if name is None:
        return "inconnu"
    if max_file_bytes is not None:
        return f"{name} (4 Go au plus par fichier)"
    return name


def check_summary(at: datetime, verified: int, damaged: int, missing: int, now: datetime) -> str:
    text = f"{moment(at, now)} : {plural(verified, 'copie relue', 'copies relues')}"
    problems: list[str] = []
    if damaged:
        problems.append(plural(damaged, "abîmée", "abîmées"))
    if missing:
        problems.append(plural(missing, "manquante", "manquantes"))
    return text + (", " + ", ".join(problems) if problems else ", aucune abîmée")


PROBLEM = {"suspect": "abîmée", "missing": "manquante"}
