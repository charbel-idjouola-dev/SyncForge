"""Day and night themes (D09.9: contrasts checked by the tests).

The owner chooses ``auto`` (follow Windows), ``light`` or ``dark`` in Settings.
"""

from dataclasses import dataclass
from enum import StrEnum


class ThemeChoice(StrEnum):
    AUTO = "auto"
    LIGHT = "light"
    DARK = "dark"


@dataclass(frozen=True, slots=True)
class Palette:
    name: str
    background: str
    sidebar: str
    card: str
    border: str
    text: str
    muted: str
    accent: str
    """Links, selected menu entry, progress bars."""
    accent_button: str
    on_accent: str
    good: str
    warning: str
    warning_background: str
    bar_track: str


LIGHT = Palette(
    name="light",
    background="#F5F6F8",
    sidebar="#EBEEF2",
    card="#FFFFFF",
    border="#D5DAE1",
    text="#15181E",
    muted="#535B68",
    accent="#1E5BB8",
    accent_button="#1E5BB8",
    on_accent="#FFFFFF",
    good="#1F6B45",
    warning="#8F4505",
    warning_background="#FDF1E4",
    bar_track="#DCE1E8",
)

DARK = Palette(
    name="dark",
    background="#121418",
    sidebar="#1A1D23",
    card="#1F232A",
    border="#343A45",
    text="#E8EAED",
    muted="#A7AFBB",
    accent="#86B4F5",
    accent_button="#2D69C7",
    on_accent="#FFFFFF",
    good="#6CCB98",
    warning="#F2A65A",
    warning_background="#3A2A1A",
    bar_track="#343A45",
)


def resolve(choice: ThemeChoice, system_is_dark: bool | None) -> Palette:
    """The palette to show. ``system_is_dark`` is ``None`` when Windows does not say."""
    if choice is ThemeChoice.DARK or (choice is ThemeChoice.AUTO and system_is_dark):
        return DARK
    return LIGHT


def _channel(value: int) -> float:
    c = value / 255
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(color: str) -> float:
    red, green, blue = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * _channel(red) + 0.7152 * _channel(green) + 0.0722 * _channel(blue)


def contrast(first: str, second: str) -> float:
    """WCAG contrast ratio, from 1 to 21."""
    a, b = sorted((luminance(first), luminance(second)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def stylesheet(p: Palette) -> str:
    """The Qt style sheet of the whole application for one palette."""
    return f"""
QWidget {{ background: {p.background}; color: {p.text}; font-size: 10pt; }}
QWidget#sidebar {{ background: {p.sidebar}; }}
QLabel#brand {{ background: transparent; font-size: 15pt; font-weight: 600; }}
QPushButton#nav {{
    background: transparent; border: none; border-radius: 8px; padding: 10px 12px;
    text-align: left; color: {p.text}; min-height: 24px;
}}
QPushButton#nav:hover {{ background: {p.card}; }}
QPushButton#nav:checked {{ background: {p.card}; font-weight: 600; color: {p.accent}; }}
QPushButton#nav:focus {{ border: 2px solid {p.accent}; }}
QPushButton#primary:focus, QPushButton#secondary:focus {{ border: 2px solid {p.text}; }}
QLabel {{ background: transparent; }}
QLabel#title {{ font-size: 20pt; font-weight: 600; }}
QLabel#section {{ font-size: 12pt; font-weight: 600; }}
QLabel#muted {{ color: {p.muted}; }}
QLabel#good {{ color: {p.good}; font-weight: 600; }}
QLabel#warning {{ color: {p.warning}; font-weight: 600; }}
QLabel#headline {{ font-size: 13pt; font-weight: 600; }}
QLabel#badge {{
    background: {p.sidebar}; color: {p.accent}; border-radius: 9px; padding: 2px 10px;
}}
QFrame#card {{ background: {p.card}; border: 1px solid {p.border}; border-radius: 12px; }}
QFrame#card QWidget {{ background: transparent; }}
QFrame#card QFrame#attention {{
    background: {p.warning_background}; border: none; border-radius: 8px;
}}
QPushButton#primary, QFrame#card QPushButton#primary {{
    background: {p.accent_button}; color: {p.on_accent}; border: none; border-radius: 8px;
    padding: 10px 18px; font-weight: 600; min-height: 24px;
}}
QPushButton#secondary, QFrame#card QPushButton#secondary {{
    background: {p.card}; color: {p.text}; border: 1px solid {p.border}; border-radius: 8px;
    padding: 10px 18px; min-height: 24px;
}}
QProgressBar, QFrame#card QProgressBar {{
    background: {p.bar_track}; border: none; border-radius: 4px; max-height: 8px;
}}
QProgressBar::chunk {{ background: {p.accent}; border-radius: 4px; }}
QProgressBar[level="warning"]::chunk, QProgressBar[level="critical"]::chunk {{
    background: {p.warning};
}}
QScrollArea {{ border: none; }}
QRadioButton {{ background: transparent; spacing: 10px; padding: 6px 0; }}
QRadioButton::indicator {{
    width: 14px; height: 14px; border-radius: 9px;
    border: 2px solid {p.muted}; background: {p.card};
}}
QRadioButton::indicator:checked {{ border: 5px solid {p.accent}; background: {p.card}; }}
QRadioButton:focus {{ color: {p.accent}; }}
QPushButton:disabled, QPushButton#primary:disabled, QPushButton#secondary:disabled,
QFrame#card QPushButton#primary:disabled, QFrame#card QPushButton#secondary:disabled {{
    background: {p.background}; color: {p.muted}; border: 1px dashed {p.border};
}}
QCheckBox {{ background: transparent; spacing: 10px; padding: 3px 0; }}
QCheckBox:focus {{ color: {p.accent}; }}
"""
