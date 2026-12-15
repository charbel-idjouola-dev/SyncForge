"""What the Réglages page shows and offers (milestone 09 k, D09-e, D09-f)."""

from dataclasses import dataclass
from datetime import timedelta

from syncforge.domain.enums import SetPolicy
from syncforge.domain.retention import RetentionPolicy

FOREVER = timedelta.max

FREQUENCY_CHOICES: tuple[tuple[str, timedelta | None], ...] = (
    ("Toutes les 6 heures", timedelta(hours=6)),
    ("Chaque jour", timedelta(days=1)),
    ("Chaque semaine", timedelta(days=7)),
    ("À la main", None),
)
"""How often the automatic pass copies a folder; once a day is the default (D07-d)."""

DEFAULT_FREQUENCY = timedelta(days=1)
DEFAULT_CHECK = timedelta(days=7)

KEEP_ALL_CHOICES: tuple[tuple[str, timedelta], ...] = (
    ("1 jour", timedelta(days=1)),
    ("7 jours", timedelta(days=7)),
    ("14 jours", timedelta(days=14)),
    ("30 jours", timedelta(days=30)),
)
DAILY_CHOICES: tuple[tuple[str, timedelta], ...] = (
    ("30 jours", timedelta(days=30)),
    ("60 jours", timedelta(days=60)),
    ("90 jours", timedelta(days=90)),
)
WEEKLY_CHOICES: tuple[tuple[str, timedelta], ...] = (
    ("6 mois", timedelta(days=182)),
    ("12 mois", timedelta(days=365)),
    ("2 ans", timedelta(days=730)),
    ("toujours", FOREVER),
)


def retention_policy(keep_all: timedelta, daily: timedelta, weekly: timedelta) -> RetentionPolicy:
    """The rules, or ``ValueError`` in French when the periods do not grow."""
    try:
        return RetentionPolicy(keep_all=keep_all, daily=daily, weekly=weekly)
    except ValueError as error:
        raise ValueError(
            "Chaque durée doit être au moins égale à la précédente : tout garder, puis une"
            " par jour, puis une par semaine."
        ) from error


@dataclass(frozen=True, slots=True)
class FolderFrequency:
    name: str
    policy: SetPolicy
    every: timedelta | None
    """``None``: copied by hand only."""
    stopped: bool


@dataclass(frozen=True, slots=True)
class AutomationView:
    scheduler_available: bool
    task_present: bool
    """The automatic pass of SyncForge is registered in the Task Scheduler."""
    startup_available: bool
    startup_on: bool
    folders: tuple[FolderFrequency, ...]
    policy: RetentionPolicy


@dataclass(frozen=True, slots=True)
class Defaults:
    """What switching the automatic copies on sets, before it is done (D09-f)."""

    folders: tuple[str, ...]
    """Copied by hand until now: once a day from now on."""
    drives: tuple[str, ...]
    """Never checked automatically until now: once a week from now on."""
