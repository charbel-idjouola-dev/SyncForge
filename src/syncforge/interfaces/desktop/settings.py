"""Display settings of the desktop application, kept next to the catalog."""

import json
from dataclasses import dataclass
from pathlib import Path

from syncforge.interfaces.desktop.theme import ThemeChoice

SETTINGS_FILE = "desktop-settings.json"


@dataclass(frozen=True, slots=True)
class DisplaySettings:
    theme: ThemeChoice = ThemeChoice.AUTO


def load_settings(folder: Path) -> DisplaySettings:
    """Unknown, missing or damaged settings fall back to the defaults."""
    try:
        data = json.loads((folder / SETTINGS_FILE).read_text(encoding="utf-8"))
        return DisplaySettings(theme=ThemeChoice(data["theme"]))
    except OSError, ValueError, KeyError, TypeError:
        return DisplaySettings()


def save_settings(folder: Path, settings: DisplaySettings) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / SETTINGS_FILE
    part = target.with_suffix(".part")
    part.write_text(json.dumps({"theme": settings.theme.value}), encoding="utf-8")
    part.replace(target)
