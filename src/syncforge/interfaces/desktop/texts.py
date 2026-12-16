"""French wording of the desktop application.

English comes with the translation milestone (D09.8): every visible sentence is
built here so that it can be translated in one place.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta

from syncforge.application.drives import CheckOutcome, CleanupOutcome
from syncforge.application.first_run import (
    Batch,
    DriveOption,
    DriveState,
    Simulation,
    Started,
    all_fit,
    space_for,
)
from syncforge.application.history import (
    DetailLine,
    Details,
    EventKind,
    HistoryEvent,
    HistoryLine,
    Outcome,
    Period,
    QuietRuns,
)
from syncforge.application.overview import AttentionItem, AttentionKind, FolderFacts, Protection
from syncforge.application.protected import (
    LEVELS_IN_ORDER,
    CopyFact,
    CopyState,
    FileProtection,
    FolderProtection,
    Level,
)
from syncforge.application.protections import RunOutcome, RunPlan
from syncforge.application.reports import (
    Decision,
    DecisionKind,
    DriveActivity,
    FolderActivity,
    PeriodReport,
)
from syncforge.application.restore import PointContent, RestorePoint
from syncforge.application.versions import Comparison, DiffKind, VersionLine, VersionState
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
    if days == 30:
        return "chaque mois"
    return f"tous les {days} jours"


def size(count: int) -> str:
    value = float(count)
    for unit in ("octets", "Ko", "Mo", "Go"):
        if value < 1024 or unit == "Go":
            if unit == "octets":
                return "1 octet" if count == 1 else f"{int(value)} octets"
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


# ----- History page (09 e) --------------------------------------------------------------

EVENT_KIND = {
    EventKind.BACKUP: "Sauvegarde",
    EventKind.MIRROR: "Miroir",
    EventKind.SYNC: "Synchronisation",
    EventKind.RESTORE: "Restauration",
    EventKind.CONFLICT: "Conflit tranché",
    EventKind.CHECK: "Vérification de la clé",
    EventKind.CLEANUP: "Nettoyage de la clé",
    EventKind.DRIVE: "Clé",
}

KIND_FILTER = {
    EventKind.BACKUP: "Sauvegardes",
    EventKind.MIRROR: "Miroirs",
    EventKind.SYNC: "Synchronisations",
    EventKind.RESTORE: "Restaurations",
    EventKind.CONFLICT: "Conflits tranchés",
    EventKind.CHECK: "Vérifications",
    EventKind.CLEANUP: "Nettoyages",
    EventKind.DRIVE: "Clés enregistrées",
}

OUTCOME = {
    Outcome.DONE: "Réussi",
    Outcome.PROBLEMS: "Avec des problèmes",
    Outcome.FAILED: "Échoué",
    Outcome.CANCELLED: "Annulé",
    Outcome.RUNNING: "En cours ou interrompu",
}

PERIOD = {
    Period.WEEK: "7 derniers jours",
    Period.MONTH: "30 derniers jours",
    Period.YEAR: "12 derniers mois",
    Period.ALL: "Depuis le début",
}

COUNTED: dict[str, tuple[str, str]] = {
    "copied": ("fichier copié", "fichiers copiés"),
    "unchanged": ("inchangé", "inchangés"),
    "unstable": (
        "fichier en cours de modification, non copié",
        "fichiers en cours de modification, non copiés",
    ),
    "error": ("erreur", "erreurs"),
    "kept": (
        "supprimé de l'ordinateur, copie gardée",
        "supprimés de l'ordinateur, copies gardées",
    ),
    "moved": ("fichier déplacé", "fichiers déplacés"),
    "trashed": ("mis à la corbeille", "mis à la corbeille"),
    "restored": ("fichier restauré", "fichiers restaurés"),
    "identical": ("déjà identique", "déjà identiques"),
    "blocked": ("bloqué", "bloqués"),
    "to_key": ("fichier copié vers la clé", "fichiers copiés vers la clé"),
    "to_pc": ("fichier copié vers l'ordinateur", "fichiers copiés vers l'ordinateur"),
    "delete_on_key": ("mis à la corbeille de la clé", "mis à la corbeille de la clé"),
    "delete_on_pc": ("mis à la corbeille de l'ordinateur", "mis à la corbeille de l'ordinateur"),
    "move_on_key": ("déplacé sur la clé", "déplacés sur la clé"),
    "move_on_pc": ("déplacé sur l'ordinateur", "déplacés sur l'ordinateur"),
    "waiting": ("en attente de votre décision", "en attente de votre décision"),
    "failed": ("échec", "échecs"),
    "verified": ("copie relue", "copies relues"),
    "damaged": ("abîmée", "abîmées"),
    "missing": ("manquante", "manquantes"),
    "deleted": ("ancienne version effacée", "anciennes versions effacées"),
}

DETAIL_WHAT = {
    "conflict": "conflit : en attente de votre décision",
    "delete_on_key": "supprimé sur l'ordinateur : copie de la clé mise à la corbeille",
    "delete_on_pc": "supprimé sur la clé : fichier de l'ordinateur mis à la corbeille",
    "deleted": "ancienne version effacée",
}

KEPT = {
    "pc": "gardé la version de l'ordinateur",
    "key": "gardé la version de la clé",
    "both": "gardé les deux versions",
}


def counted(key: str, count: int) -> str:
    one, many = COUNTED.get(key, (key, key))
    return f"{number(count)} {one if count < 2 else many}"


def event_title(event: HistoryEvent) -> str:
    """``Sauvegarde « Documents »``: the action and what it concerns."""
    return f"{EVENT_KIND[event.kind]} « {event.subject} »"


def event_summary(event: HistoryEvent) -> str:
    match event.kind:
        case EventKind.CONFLICT:
            return f"{event.note} : {KEPT.get(event.detail or '', event.detail or '')}"
        case EventKind.DRIVE:
            if event.detail == "enrolled":
                return f"Clé « {event.subject} » enregistrée"
            return f"Clé renommée « {event.subject} »"
        case EventKind.CLEANUP:
            return (
                f"{counted('deleted', event.count('deleted'))}, {size(event.bytes_copied)} libérés"
            )
        case _:
            pass
    parts = [counted(key, n) for key, n in event.counts if n]
    if event.quiet:
        text = "Rien de changé"
        if parts:
            text += f" ({', '.join(parts)})"
        return text
    text = ", ".join(parts) or "Rien à faire"
    if event.bytes_copied:
        text += f" · {size(event.bytes_copied)}"
    if event.note and event.outcome is not Outcome.DONE:
        text += f" · {event.note}"
    return text


def quiet_runs(group: QuietRuns, now: datetime) -> tuple[str, str, str, str]:
    """(when, action, subject, summary) of grouped runs that changed nothing."""
    first, last = group.first.astimezone(), group.last.astimezone()
    if first.date() == last.date():
        day = moment(group.first, now).rsplit(" à ", 1)[0]
        when = f"{day} de {first:%H:%M} à {last:%H:%M}"
    else:
        when = f"du {moment(group.first, now)} au {moment(group.last, now)}"
    return (
        when,
        "Passages sans changement",
        ", ".join(group.subjects),
        f"{plural(len(group.events), 'passage')}, rien de changé",
    )


def detail_line(line: DetailLine) -> str:
    if not line.done:
        what = DETAIL_WHAT["conflict"] if line.what == "conflict" else "échec"
        if line.what in ("delete_on_key", "delete_on_pc"):
            what = "suppression en attente de votre décision"
    else:
        what = DETAIL_WHAT.get(line.what) or COUNTED.get(line.what, (line.what, ""))[0]
    text = f"{line.path} — {what}"
    if line.note and (not line.done or line.what in ("error", "unstable", "blocked")):
        text += f" ({line.note})"
    return text


def history_report(
    lines: Sequence[HistoryLine],
    details: Mapping[str, Details],
    *,
    now: datetime,
    filters: str,
) -> str:
    """The readable report (TXT): what the person sees, with the files of the problems."""
    out = [
        "Rapport SyncForge — historique",
        f"Fait {moment(now, now)} (heure de cet ordinateur)",
        f"Filtres : {filters}",
        "",
    ]
    if not lines:
        out.append("Rien dans cette période.")
    for line in lines:
        if isinstance(line, QuietRuns):
            when, action, subject, summary = quiet_runs(line, now)
            out.append(f"- {when} · {action} · {subject} · {summary}")
            continue
        out.append(
            f"- {moment(line.at, now)} · {event_title(line)}"
            f" · {OUTCOME[line.outcome]} · {event_summary(line)}"
        )
        found = details.get(line.ref)
        if found is not None:
            out.extend(f"    {detail_line(d)}" for d in found.lines)
            if found.total > len(found.lines):
                out.append(f"    … et {number(found.total - len(found.lines))} autres")
    out.append("")
    return "\n".join(out)


# ----- First-run assistant (09 f) -------------------------------------------------------

DRIVE_STATE = {
    DriveState.READY: "prête",
    DriveState.NEW: "nouvelle : SyncForge la préparera",
    DriveState.NOT_REMOVABLE: "pas une clé amovible : SyncForge n'y écrit pas",
    DriveState.EXTERNAL_OFF: "disque dur externe : pas encore pris en charge",
    DriveState.READ_ONLY: "protégée en écriture",
    DriveState.UNCERTAIN: "SyncForge n'est pas certain de son identité : il n'y écrit pas",
}

POLICY_CHOICE = {
    SetPolicy.VERSIONED: (
        "Sauvegarde avec versions (conseillé)",
        "Chaque fichier est copié sur la clé. Quand il change, l'ancienne version y reste"
        " gardée. Rien n'est jamais effacé de la clé.",
    ),
    SetPolicy.MIRROR: (
        "Miroir",
        "La clé suit exactement le dossier. Un fichier supprimé de l'ordinateur ne part"
        " dans la corbeille de la clé qu'avec votre accord.",
    ),
    SetPolicy.TWO_WAY: (
        "Synchronisation deux sens",
        "Ce qui change d'un côté va de l'autre, pratique entre deux ordinateurs. Attention :"
        " une erreur faite d'un côté passe aussi de l'autre (les anciennes versions restent"
        " gardées et les conflits vous attendent).",
    ),
}


def drive_choice(option: DriveOption) -> str:
    name = f"« {option.label} »" if option.label else "Sans nom"
    text = f"{name} ({option.mount_point}) — {DRIVE_STATE[option.state]}"
    if option.usable and option.free_bytes is not None:
        text += f" · {size(option.free_bytes)} libres"
    return text


def policy_name(policy: SetPolicy) -> str:
    return POLICY_CHOICE[policy][0].removesuffix(" (conseillé)")


PREPARED_FIRST = (
    "La clé sera d'abord préparée : SyncForge y crée le dossier .syncforge."
    " Vos fichiers sur la clé ne sont pas touchés, rien n'est formaté."
)


def simulation_text(simulation: Simulation) -> list[str]:
    lines = [
        f"« {simulation.name} » : {policy_name(simulation.policy)}",
        f"Vers : {simulation.destination}",
        f"À copier vers la clé : {plural(simulation.files, 'fichier')},"
        f" {size(simulation.bytes_to_copy)}",
    ]
    if simulation.from_drive:
        already = plural(simulation.from_drive, "fichier")
        lines.append(f"Déjà sur la clé, à copier vers l'ordinateur : {already}")
    lines.append(
        f"Place libre sur la clé : {size(simulation.free_bytes)}"
        + (
            " — c'est assez."
            if simulation.enough_space
            else f" — pas assez ({size(simulation.space_needed)} nécessaires avec la réserve)."
        )
    )
    if simulation.unreadable:
        lines.append(
            f"{plural(len(simulation.unreadable), 'dossier illisible', 'dossiers illisibles')} :"
            " il sera ignoré, le reste est copié."
        )
    if simulation.prepare_drive:
        lines.append(PREPARED_FIRST)
    lines.append("Votre dossier est seulement lu : aucun de vos fichiers n'est modifié.")
    return lines


def simulations_text(simulations: Sequence[Simulation]) -> list[str]:
    """One folder: its whole simulation. Several: a line each, then the total."""
    if len(simulations) == 1:
        return simulation_text(simulations[0])
    first = simulations[0]
    lines = [f"{plural(len(simulations), 'dossier')} : {policy_name(first.policy)}"]
    for one in simulations:
        line = f"• « {one.name} » : {plural(one.files, 'fichier')}, {size(one.bytes_to_copy)}"
        if one.from_drive:
            already = plural(one.from_drive, "fichier")
            line += f" ; déjà sur la clé, à copier vers l'ordinateur : {already}"
        if one.unreadable:
            count = plural(len(one.unreadable), "dossier illisible", "dossiers illisibles")
            line += f" ; {count}, ignoré" + ("s" if len(one.unreadable) > 1 else "")
        lines += [line, f"   vers {one.destination}"]
    files = sum(s.files for s in simulations)
    total = sum(s.bytes_to_copy for s in simulations)
    free = min(s.free_bytes for s in simulations)
    lines.append(f"En tout, à copier vers la clé : {plural(files, 'fichier')}, {size(total)}")
    lines.append(
        f"Place libre sur la clé : {size(free)}"
        + (
            " — c'est assez."
            if all_fit(simulations)
            else f" — pas assez ({size(space_for(simulations))} nécessaires avec la réserve)."
        )
    )
    if first.prepare_drive:
        lines.append(PREPARED_FIRST)
    if first.policy is SetPolicy.TWO_WAY and any(s.from_drive for s in simulations):
        lines.append("Les fichiers déjà sur la clé seront ajoutés à vos dossiers.")
    else:
        lines.append("Vos dossiers sont seulement lus : aucun de vos fichiers n'est modifié.")
    return lines


def batch_text(batch: Batch) -> str:
    if len(batch.started) == 1 and not batch.refused and not batch.skipped:
        return started_text(batch.started[0])
    followed = len(batch.started)
    if batch.done:
        lines = [f"C'est fait : vos {number(followed)} dossiers sont protégés."]
    else:
        lines = ["Terminé, mais tout n'a pas été copié."]
    for one in batch.started:
        line = f"• « {one.name} » : {plural(one.copied, 'fichier copié', 'fichiers copiés')}"
        line += f" vers la clé ({size(one.bytes_copied)})"
        if one.to_computer:
            line += f", {number(one.to_computer)} vers l'ordinateur"
        if one.failed:
            line += f" ; non copiés : {', '.join(one.failed[:3])}"
            line += "…" if len(one.failed) > 3 else ""
        elif one.status == "cancelled":
            line += " ; arrêté, le reste sera copié la prochaine fois"
        elif not one.done:
            line += f" ; interrompu : {one.note}"
        lines.append(line + ".")
    lines += [f"• « {name} » : pas protégé. {reason}" for name, reason in batch.refused]
    lines += [f"• « {name} » : pas commencé, pas protégé." for name in batch.skipped]
    problem = next((s.recovery_problem for s in batch.started if s.recovery_problem), None)
    if problem:
        lines.append(f"Les fichiers de secours de la clé n'ont pas pu être mis à jour : {problem}")
    return "\n".join(lines)


def started_text(started: Started) -> str:
    if started.status == "cancelled":
        head = "Copie arrêtée à votre demande."
    elif started.done:
        head = "C'est fait : votre dossier est protégé."
    else:
        head = "Terminé, mais des fichiers n'ont pas pu être copiés."
    parts = [
        head,
        f"{plural(started.copied, 'fichier copié', 'fichiers copiés')} vers la clé"
        f" ({size(started.bytes_copied)}).",
    ]
    if started.to_computer:
        parts.append(
            f"{plural(started.to_computer, 'fichier copié', 'fichiers copiés')} vers l'ordinateur."
        )
    if started.failed:
        listed = ", ".join(started.failed[:5])
        more = f" et {number(len(started.failed) - 5)} autres" if len(started.failed) > 5 else ""
        parts.append(f"Non copiés : {listed}{more}. Ils seront retentés la prochaine fois.")
    if started.status == "cancelled":
        parts.append("Ce qui est copié est gardé ; le reste sera copié la prochaine fois.")
    if started.recovery_problem:
        parts.append(
            "Les fichiers de secours de la clé n'ont pas pu être mis à jour :"
            f" {started.recovery_problem}"
        )
    else:
        parts.append("Les fichiers de secours de la clé sont à jour.")
    return " ".join(parts)


# ----- Copy now, stop following (09 g) ------------------------------------------------------


def stopped_state(folder: FolderFacts, now: datetime) -> str:
    assert folder.stopped_at is not None
    return (
        f"Suivi arrêté {moment(folder.stopped_at, now)} : les copies restent sur"
        f" « {folder.drive_label} », restaurables"
    )


def pending_deletions(name: str, count: int) -> str:
    deleted = plural(count, "fichier supprimé", "fichiers supprimés")
    return f"{deleted} de « {name} » : à décider dans la page Décisions"


def stop_following_text(folder: FolderFacts) -> str:
    return (
        f"SyncForge ne copiera plus « {folder.name} », ni depuis l'application ni par les"
        " tâches automatiques.\n\n"
        f"Rien n'est effacé : les copies restent sur la clé « {folder.drive_label} »,"
        " restaurables depuis la page Restaurer, et l'historique reste visible.\n\n"
        "Vous pourrez reprendre le suivi à tout moment."
    )


def run_outcome(outcome: RunOutcome) -> str:
    if outcome.status == "cancelled":
        head = f"« {outcome.name} » : copie arrêtée à votre demande."
    elif outcome.done:
        head = f"« {outcome.name} » : c'est à jour."
    else:
        head = f"« {outcome.name} » : terminé, mais des fichiers n'ont pas pu être copiés."
    parts = [
        head,
        f"{plural(outcome.copied, 'fichier copié', 'fichiers copiés')} vers la clé"
        f" ({size(outcome.bytes_copied)})."
        if outcome.copied
        else "Rien de nouveau à copier vers la clé.",
    ]
    if outcome.to_computer:
        parts.append(
            f"{plural(outcome.to_computer, 'fichier copié', 'fichiers copiés')} vers l'ordinateur."
        )
    if outcome.failed:
        listed = ", ".join(outcome.failed[:5])
        more = f" et {number(len(outcome.failed) - 5)} autres" if len(outcome.failed) > 5 else ""
        parts.append(f"Non copiés : {listed}{more}. Ils seront retentés la prochaine fois.")
    if outcome.note:
        parts.append(outcome.note)
    if outcome.deletions_waiting:
        deleted = plural(outcome.deletions_waiting, "fichier supprimé", "fichiers supprimés")
        names = ", ".join(outcome.deleted[:5])
        more = f" et {number(len(outcome.deleted) - 5)} autres" if len(outcome.deleted) > 5 else ""
        listed = f" ({names}{more})" if names else ""
        parts.append(f"{deleted}{listed} : rien n'est effacé, à décider dans la page Décisions.")
    if outcome.conflicts_waiting:
        parts.append(f"{plural(outcome.conflicts_waiting, 'conflit')} à trancher dans Décisions.")
    if outcome.recovery_problem:
        parts.append(
            "Les fichiers de secours de la clé n'ont pas pu être mis à jour :"
            f" {outcome.recovery_problem}"
        )
    return " ".join(parts)


# ----- Plan before a copy, exclusion rules (09 i) -------------------------------------------


def _some(paths: Sequence[str], limit: int = 5) -> str:
    shown = ", ".join(paths[:limit])
    more = f" et {number(len(paths) - limit)} autres" if len(paths) > limit else ""
    return f" ({shown}{more})"


def plan_text(plan: RunPlan) -> list[str]:
    """Lines of the plan window, in the order a person reads them."""
    lines: list[str] = []
    if plan.new:
        lines.append(f"Nouveaux, copiés vers la clé : {number(len(plan.new))}{_some(plan.new)}")
    if plan.modified:
        lines.append(
            f"Modifiés, copiés vers la clé : {number(len(plan.modified))}{_some(plan.modified)}"
            " — l'ancienne version reste sur la clé"
        )
    if plan.moved:
        moves = [f"{old} → {new}" for old, new in plan.moved]
        lines.append(f"Déplacés ou renommés : {number(len(moves))}{_some(moves, 3)}")
    if plan.to_computer:
        lines.append(
            f"Copiés de la clé vers l'ordinateur : {number(len(plan.to_computer))}"
            f"{_some(plan.to_computer)} — l'ancien fichier de l'ordinateur est d'abord mis à l'abri"
        )
    if plan.deleted:
        if plan.policy is SetPolicy.VERSIONED:
            after = "leurs copies restent sur la clé"
        else:
            after = "rien n'est effacé : à décider dans la page Décisions"
        deleted = f"{number(len(plan.deleted))}{_some(plan.deleted)}"
        lines.append(f"Supprimés de l'ordinateur : {deleted} — {after}")
    if plan.deleted_on_drive:
        lines.append(
            f"Supprimés de la clé : {number(len(plan.deleted_on_drive))}"
            f"{_some(plan.deleted_on_drive)}"
            " — rien n'est effacé : à décider dans la page Décisions"
        )
    if plan.conflicts:
        lines.append(f"{plural(plan.conflicts, 'conflit')} à trancher dans la page Décisions")
    if plan.nothing_to_copy:
        lines.append("Rien de nouveau à copier.")
    lines.append(f"Sans changement : {plural(plan.unchanged, 'fichier')}")
    space = "c'est assez" if plan.enough_space else "ce n'est PAS assez : libérez de la place"
    lines.append(
        f"À copier : {size(plan.bytes_to_copy)} · place libre sur la clé :"
        f" {size(plan.free_bytes)} — {space}"
    )
    if plan.rules:
        lines.append(f"Exclusions appliquées : {', '.join(plan.rules)}")
    if plan.unreadable:
        unreadable = f"{number(len(plan.unreadable))}{_some(plan.unreadable, 3)}"
        lines.append(f"Dossiers illisibles, ignorés : {unreadable}")
    lines.append("Rien n'a encore été écrit.")
    return lines


RULES_EXPLANATION = (
    "Un fichier exclu n'est plus copié. Ce qui a déjà été copié reste sur la clé,"
    " restaurable, et n'est jamais proposé à la suppression. Un nom ou un modèle"
    " (« *.tmp », « node_modules ») vaut partout dans le dossier ; un chemin"
    " (« Brouillons/Anciens ») vaut pour ce sous-dossier et tout ce qu'il contient."
)

TWO_WAY_RULES = "Exclusions : pas encore possibles pour une synchronisation deux sens"


# ----- Actions on a drive (09 j) ------------------------------------------------------

PROBLEMS_LISTED = 10


def check_outcome(outcome: CheckOutcome) -> str:
    """The summary after "Vérifier maintenant"."""
    name = f"« {outcome.label} »"
    read = f"{plural(outcome.verified, 'copie relue', 'copies relues')} et intacte"
    read += "s" if outcome.verified > 1 else ""
    head = (
        f"Vérification de {name} arrêtée : {read} jusque-là."
        if outcome.cancelled
        else f"Vérification de {name} terminée : {read}."
    )
    lines = [head]
    problems = [(p, "abîmée") for p in outcome.damaged] + [
        (p, "manquante") for p in outcome.missing
    ]
    if problems:
        lines.append(
            plural(len(problems), "copie abîmée ou manquante", "copies abîmées ou manquantes")
            + " : elles ne servent plus. La prochaine sauvegarde recopie les fichiers encore"
            " présents sur l'ordinateur. Rien n'a été supprimé."
        )
        lines += [f"  {path} : {state}" for path, state in problems[:PROBLEMS_LISTED]]
        if len(problems) > PROBLEMS_LISTED:
            lines.append(f"  … et {len(problems) - PROBLEMS_LISTED} autres")
    elif not outcome.cancelled:
        lines.append("Aucune copie abîmée ni manquante. Rien n'a été modifié sur le support.")
    if outcome.edited:
        lines.append(
            plural(outcome.edited, "fichier modifié", "fichiers modifiés")
            + " sur le support depuis la dernière synchronisation : la prochaine s'en occupe."
        )
    if outcome.recovery_problem:
        lines.append(f"Fichiers de récupération : {outcome.recovery_problem}")
    return "\n".join(lines)


def cleanup_outcome(outcome: CleanupOutcome) -> str:
    lines = [
        f"Nettoyage de « {outcome.label} » : "
        + plural(outcome.deleted, "ancienne version supprimée", "anciennes versions supprimées")
        + f", {size(outcome.freed_bytes)} libérés."
    ]
    if outcome.kept:
        lines.append(plural(len(outcome.kept), "version gardée", "versions gardées") + " :")
        lines += [f"  {path} : {reason}" for path, reason in outcome.kept[:PROBLEMS_LISTED]]
    if outcome.unrecorded:
        lines.append(
            plural(len(outcome.unrecorded), "version supprimée", "versions supprimées")
            + " du support mais pas notée dans le catalogue :"
        )
        lines += [f"  {path} : {reason}" for path, reason in outcome.unrecorded[:PROBLEMS_LISTED]]
    if outcome.recovery_problem:
        lines.append(f"Fichiers de récupération : {outcome.recovery_problem}")
    return "\n".join(lines)


# ----- Données protégées (09 m, D09-g) ----------------------------------------------------

LEVEL = {
    Level.SEVERAL: "Plusieurs supports",
    Level.SINGLE: "Copie unique",
    Level.OLDER: "Copie plus ancienne",
    Level.NEVER: "Jamais copié",
    Level.DAMAGED: "Copie abîmée",
}

LEVEL_MEANING = {
    Level.SEVERAL: "Des copies à jour sont sur au moins deux supports différents.",
    Level.SINGLE: (
        "Une copie à jour existe, mais sur un seul support : si ce support est perdu,"
        " il n'y a plus de copie."
    ),
    Level.OLDER: (
        "Le fichier a changé sur l'ordinateur depuis sa dernière copie :"
        " la copie est plus ancienne. La prochaine copie le mettra à jour."
    ),
    Level.NEVER: "Ce fichier n'a encore jamais été copié.",
    Level.DAMAGED: (
        "Une vérification a trouvé sa copie abîmée ou absente."
        " La prochaine copie la refera à partir du fichier de l'ordinateur."
    ),
}

COPY_STATE = {
    CopyState.CURRENT: "à jour",
    CopyState.OLDER: "plus ancienne que le fichier",
    CopyState.DAMAGED: "abîmée ou absente",
}


def copy_line(copy: CopyFact, now: datetime) -> str:
    """``Sauvegarde « Documents » sur « KEY » : à jour, copiée hier à 19:46``."""
    text = f"{POLICY[copy.policy]} « {copy.protection} » sur « {copy.drive_label} » :"
    text += f" {COPY_STATE[copy.state]}"
    if copy.copied_at is not None:
        text += f", copiée {moment(copy.copied_at, now)}"
    return text


def drives_count(file: FileProtection) -> str:
    """The Copies column: ``2 supports à jour``, ``1 support, copie plus ancienne``...

    Every copy is counted (by drive), not only the current ones (lab 09 m: a changed
    file showed "aucun support" while its copy was listed below)."""
    if not file.copies:
        return "aucune copie"
    if file.drives:
        return f"{plural(file.drives, 'support')} à jour"
    held = len({c.volume_id for c in file.copies})
    state = "plus ancienne" if file.level is Level.OLDER else "abîmée"
    return f"{plural(held, 'support')}, copie {state}"


def protections_line(folder: FolderProtection) -> str:
    if not folder.protections:
        return "Plus aucune protection."
    parts = [
        f"{POLICY[p.policy]} vers « {p.drive_label} »" + (" (plus suivi)" if p.stopped else "")
        for p in folder.protections
    ]
    return " · ".join(parts)


# ----- Historique des versions (09 n, D09-h) ----------------------------------------------

VERSION_STATE = {
    VersionState.AVAILABLE: "intacte",
    VersionState.SUSPECT: "abîmée",
    VersionState.MISSING: "absente du support",
}


def version_kind(version: VersionLine) -> str:
    if version.current:
        return "Actuelle"
    if version.in_trash:
        return "Supprimée de l'ordinateur"
    return "Ancienne version"


def version_state(version: VersionLine, now: datetime) -> str:
    text = VERSION_STATE[version.state]
    if version.last_verified_at is not None:
        text += f" (vérifiée {moment(version.last_verified_at, now)})"
    return text


def comparison_text(result: Comparison, now: datetime) -> str:
    older = moment(result.older.saved_at, now)
    newer = moment(result.newer.saved_at, now)
    head = f"De la version enregistrée {older} à celle enregistrée {newer}"
    if result.kind is DiffKind.SAME:
        return f"{head}\nMême contenu : les deux versions sont identiques."
    if result.kind is DiffKind.FACTS:
        return "\n".join(
            [
                head,
                "Ce n'est pas un texte, ou il fait plus de 2 Mo : seuls ses repères sont comparés.",
                f"Taille : {size(result.older.size_bytes)} → {size(result.newer.size_bytes)}",
                f"Empreinte : {result.older.sha256[:16]}… → {result.newer.sha256[:16]}…",
            ]
        )
    lines = [
        head,
        f"{plural(result.added, 'ligne ajoutée', 'lignes ajoutées')},"
        f" {plural(result.removed, 'ligne retirée', 'lignes retirées')}"
        " (+ ajoutée, - retirée).",
        "",
        *result.lines,
    ]
    if result.more:
        lines.append(f"… et {plural(result.more, 'autre ligne')} de différences.")
    return "\n".join(lines)


# ----- Points de restauration (09 o, D09-i) -----------------------------------------------


def point_choice(point: RestorePoint, now: datetime) -> str:
    """``15 déc. 2026 à 19:46 — 128 fichiers``."""
    when = moment(point.at, now)
    return f"{when[:1].upper()}{when[1:]} — {plural(point.files, 'fichier')}"


def point_note(content: PointContent, now: datetime) -> str:
    count = len(content.files)
    how = "tel qu'il était" if count == 1 else "tels qu'ils étaient"
    lines = [
        f"L'état du dossier {moment(content.point.at, now)} :"
        f" {plural(count, 'fichier')} à remettre {how}."
    ]
    if content.newer:
        added = plural(content.newer, "fichier ajouté", "fichiers ajoutés")
        lines.append(f"{added} depuis : jamais touché(s), rien n'est supprimé.")
    if content.unavailable:
        names = ", ".join(content.unavailable[:5])
        more = len(content.unavailable) - 5
        lines.append(
            f"Point incomplet : {plural(len(content.unavailable), 'fichier')} n'a (n'ont)"
            f" plus sa version de ce moment sur la clé (nettoyage ou copie abîmée) : {names}"
            + (f" et {more} autres." if more > 0 else ".")
        )
    return "\n".join(lines)


# ----- Rapports (09 p, D09.6, D09-j) ------------------------------------------------------

_CHOICE = {"pc": "garder l'ordinateur", "key": "garder la clé", "both": "garder les deux"}


def _every(detail: str | None) -> str:
    if not detail or detail == "none":
        return "à la main"
    hours = int(detail.removesuffix("h"))
    return period(timedelta(hours=hours))


def _days(text: str) -> str:
    return "sans limite" if text == "forever" else plural(int(text.removesuffix("d")), "jour")


def decision_text(decision: Decision, now: datetime) -> str:
    """What the person decided, in one sentence."""
    K, subject, detail = DecisionKind, decision.subject, decision.detail or ""
    version = (
        f" (version {moment(decision.about_at, now)})" if decision.about_at is not None else ""
    )
    match decision.kind:
        case K.CONFLICT:
            path, _, choice = detail.partition("\t")
            return f"Conflit sur {path} dans « {subject} » : {_CHOICE.get(choice, choice)}"
        case K.DELETIONS:
            chosen, _, proposed = detail.partition("/")
            return (
                f"Suppressions dans « {subject} » : {chosen} acceptée(s) sur {proposed}"
                " proposée(s), mises à la corbeille de la clé"
            )
        case K.PROTECT:
            return f"Version protégée : {detail}{version}, « {subject} »"
        case K.UNPROTECT:
            return f"Version plus protégée : {detail}{version}, « {subject} »"
        case K.RULE_ADDED:
            return f"Règle d'exclusion ajoutée à « {subject} » : {detail}"
        case K.RULE_REMOVED:
            return f"Règle d'exclusion retirée de « {subject} » : {detail}"
        case K.STOPPED:
            return f"« {subject} » n'est plus suivi (ses copies restent sur la clé)"
        case K.RESUMED:
            return f"« {subject} » est de nouveau suivi"
        case K.DRIVE_RENAMED:
            if subject == detail:  # known before 0.25: the old name was not kept
                return f"Clé renommée « {detail} »"
            return f"Clé « {subject} » renommée « {detail} »"
        case K.CLEANUP:
            gone = plural(
                int(detail or 0), "ancienne version supprimée", "anciennes versions supprimées"
            )
            return f"Nettoyage de « {subject} » : {gone}"
        case K.AUTOMATIC_ON:
            return "Copies automatiques activées"
        case K.AUTOMATIC_OFF:
            return "Copies automatiques désactivées"
        case K.FREQUENCY:
            return f"Fréquence de « {subject} » : {_every(detail)}"
        case K.CHECK_FREQUENCY:
            return f"Vérification automatique de « {subject} » : {_every(detail)}"
        case K.RETENTION:
            keep_all, daily, weekly = [*detail.split(), "0d", "0d", "0d"][:3]
            return (
                f"Règles de conservation : tout pendant {_days(keep_all)}, une par jour"
                f" pendant {_days(daily)}, une par semaine pendant {_days(weekly)}"
            )
        case K.STARTUP:
            return "Démarrage avec Windows " + ("activé" if detail == "on" else "désactivé")


def folder_activity(activity: FolderActivity) -> str:
    text = (
        f"{POLICY_OF_KIND[activity.kind]} « {activity.name} » :"
        f" {plural(activity.runs, 'passage')},"
        f" {plural(activity.copied, 'fichier copié', 'fichiers copiés')}"
        f" ({size(activity.bytes_copied)})"
    )
    if activity.failed_runs:
        failed = plural(
            activity.failed_runs, "passage en échec ou incomplet", "passages en échec ou incomplets"
        )
        text += f", {failed}"
    if activity.problems:
        text += f", {plural(activity.problems, 'fichier non copié', 'fichiers non copiés')}"
    return text


POLICY_OF_KIND = {
    EventKind.BACKUP: "Sauvegarde",
    EventKind.MIRROR: "Miroir",
    EventKind.SYNC: "Deux sens",
}


def drive_activity(activity: DriveActivity) -> str:
    text = f"Clé « {activity.label} » : {plural(activity.checks, 'vérification')}"
    if activity.checks:
        text += (
            f", {plural(activity.damaged, 'copie abîmée ou absente', 'copies abîmées ou absentes')}"
            if activity.damaged
            else ", aucune copie abîmée"
        )
    if activity.deleted_versions:
        cleaned = plural(
            activity.deleted_versions, "ancienne version nettoyée", "anciennes versions nettoyées"
        )
        text += f", {cleaned}"
    if activity.used_ratio is not None:
        text += f", pleine à {round(activity.used_ratio * 100)} %"
    if activity.free_bytes is not None:
        text += f" ({size(activity.free_bytes)} libres)"
    return text


def protection_line(report: PeriodReport) -> str:
    parts = [f"{LEVEL[level]} : {number(report.files(level))}" for level in LEVELS_IN_ORDER[::-1]]
    return " · ".join(parts)


def period_report(report: PeriodReport, now: datetime) -> str:
    """The readable report (TXT)."""
    out = [
        "Rapport SyncForge — bilan",
        f"Période : {PERIOD[report.period].lower()}, fait {moment(now, now)}"
        " (heure de cet ordinateur)",
        "",
        f"Protection aujourd'hui ({plural(report.all_files, 'fichier')} suivis) :",
        f"  {protection_line(report)}",
    ]
    if report.excluded:
        out.append(
            f"  {plural(report.excluded, 'fichier exclu', 'fichiers exclus')} par vos règles"
        )
    out += ["", "Copies :"]
    out += [f"  {folder_activity(a)}" for a in report.folders] or ["  Aucune copie sur la période."]
    out += ["", "Clés :"]
    out += [f"  {drive_activity(d)}" for d in report.drives] or ["  Aucune clé."]
    out += [
        "",
        f"Restaurations : {number(report.restores)}"
        f" ({plural(report.restored, 'fichier restauré', 'fichiers restaurés')})",
        f"Conflits tranchés : {number(report.conflicts_decided)}",
        "",
        "Ce qui n'a pas marché :",
    ]
    out += [
        f"  {moment(e.at, now)} — {event_title(e)} : {event_summary(e)}"
        + (f" ({e.note})" if e.note else "")
        for e in report.problems
    ] or ["  Rien."]
    out += ["", "Vos décisions :"]
    out += [f"  {moment(d.at, now)} — {decision_text(d, now)}" for d in report.decisions] or [
        "  Aucune sur la période."
    ]
    return "\n".join(out) + "\n"
