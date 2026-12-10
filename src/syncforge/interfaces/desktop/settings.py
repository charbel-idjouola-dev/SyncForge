"""Display settings of the desktop application, kept next to the catalog."""

import json
from dataclasses import dataclass
from pathlib import Path

from syncforge.interfaces.desktop.theme import ThemeChoice

SETTINGS_FILE = "desktop-settings.json"


@dataclass(frozen=True, slots=True)
class DisplaySettings:
    theme: ThemeChoice = ThemeChoice.AUTO
    tray_hint_shown: bool = False
    """The bubble "SyncForge reste près de l'horloge" was shown once (09 h)."""


def load_settings(folder: Path) -> DisplaySettings:
    """Unknown, missing or damaged settings fall back to the defaults."""
    try:
        data = json.loads((folder / SETTINGS_FILE).read_text(encoding="utf-8"))
        return DisplaySettings(
            theme=ThemeChoice(data["theme"]),
            tray_hint_shown=data.get("tray_hint_shown") is True,
        )
    except OSError, ValueError, KeyError, TypeError:
        return DisplaySettings()


def save_settings(folder: Path, settings: DisplaySettings) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / SETTINGS_FILE
    part = target.with_suffix(".part")
    data = {"theme": settings.theme.value, "tray_hint_shown": settings.tray_hint_shown}
    part.write_text(json.dumps(data), encoding="utf-8")
    part.replace(target)
