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


def plural(count: int, word: str, many: str | None = None) -> str:
    return f"{count} {word if count < 2 else (many or word + 's')}"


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
