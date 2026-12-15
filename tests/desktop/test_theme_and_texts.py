"""Day and night themes, saved display settings, French wording."""

from dataclasses import fields
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QPushButton

from syncforge.application.overview import AttentionItem, AttentionKind
from syncforge.interfaces.desktop import texts
from syncforge.interfaces.desktop.settings import (
    SETTINGS_FILE,
    DisplaySettings,
    load_settings,
    save_settings,
)
from syncforge.interfaces.desktop.theme import (
    DARK,
    LIGHT,
    Palette,
    ThemeChoice,
    contrast,
    resolve,
    stylesheet,
)
from syncforge.interfaces.desktop.widgets import card

pytestmark = pytest.mark.desktop
FOREGROUNDS = ("text", "muted", "accent", "good", "warning")
BACKGROUNDS = ("background", "sidebar", "card")


@pytest.mark.parametrize("palette", [LIGHT, DARK], ids=["light", "dark"])
def test_every_text_colour_is_readable(palette: Palette) -> None:
    """WCAG AA: 4.5:1 for normal text (D09.9), in both themes."""
    for foreground in FOREGROUNDS:
        for background in BACKGROUNDS:
            ratio = contrast(getattr(palette, foreground), getattr(palette, background))
            assert ratio >= 4.5, f"{palette.name}: {foreground} on {background} = {ratio:.2f}"
    assert contrast(palette.on_accent, palette.accent_button) >= 4.5
    assert contrast(palette.warning, palette.warning_background) >= 4.5
    assert contrast(palette.text, palette.warning_background) >= 4.5


def test_contrast_reference_values() -> None:
    assert contrast("#000000", "#FFFFFF") == pytest.approx(21)
    assert contrast("#777777", "#777777") == pytest.approx(1)


def test_the_two_themes_really_differ() -> None:
    for field in fields(Palette):
        if field.name not in {"name", "on_accent"}:
            assert getattr(LIGHT, field.name) != getattr(DARK, field.name), field.name
    assert stylesheet(LIGHT) != stylesheet(DARK)


@pytest.mark.parametrize(
    ("choice", "system", "expected"),
    [
        (ThemeChoice.AUTO, True, DARK),
        (ThemeChoice.AUTO, False, LIGHT),
        (ThemeChoice.AUTO, None, LIGHT),
        (ThemeChoice.LIGHT, True, LIGHT),
        (ThemeChoice.DARK, False, DARK),
    ],
)
def test_choice_and_windows_setting(
    choice: ThemeChoice, system: bool | None, expected: Palette
) -> None:
    assert resolve(choice, system) is expected


def test_settings_are_kept(tmp_path: Path) -> None:
    assert load_settings(tmp_path) == DisplaySettings(ThemeChoice.AUTO)
    save_settings(tmp_path, DisplaySettings(ThemeChoice.DARK))
    assert load_settings(tmp_path).theme is ThemeChoice.DARK
    assert [p.name for p in tmp_path.iterdir()] == [SETTINGS_FILE]


@pytest.mark.parametrize("content", ["{", '{"theme": "pink"}', "[]", ""])
def test_damaged_settings_fall_back_to_automatic(tmp_path: Path, content: str) -> None:
    (tmp_path / SETTINGS_FILE).write_text(content, encoding="utf-8")
    assert load_settings(tmp_path) == DisplaySettings()


def test_moments_and_periods() -> None:
    now = datetime.now(UTC)
    assert texts.moment(now, now).startswith("aujourd'hui à ")
    assert texts.moment(now - timedelta(days=1), now).startswith("hier à ")
    assert texts.moment(now + timedelta(days=1), now).startswith("demain à ")
    old = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    assert texts.moment(old, old + timedelta(days=10)).startswith("5 déc. 2026 à ")
    assert texts.period(timedelta(hours=1)) == "toutes les heures"
    assert texts.period(timedelta(hours=6)) == "toutes les 6 heures"
    assert texts.period(timedelta(days=1)) == "chaque jour"
    assert texts.period(timedelta(days=7)) == "chaque semaine"
    assert texts.period(timedelta(days=3)) == "tous les 3 jours"


def test_sizes_and_plurals() -> None:
    assert texts.size(12) == "12 octets"
    assert texts.size(1536) == "1,5 Ko"
    assert texts.size(4 * 1024**3) == "4,0 Go"
    assert texts.plural(1, "conflit") == "1 conflit"
    assert texts.plural(2, "conflit") == "2 conflits"
    assert texts.attention(AttentionItem(AttentionKind.DAMAGED_COPIES, "KEY")) == (
        "1 copie abîmée ou manquante sur « KEY »"
    )


@pytest.mark.parametrize("palette", [LIGHT, DARK], ids=["light", "dark"])
@pytest.mark.parametrize("kind", ["primary", "secondary"])
def test_a_disabled_button_looks_disabled(qapp: QApplication, palette: Palette, kind: str) -> None:
    """Inside a card too, where the card's own button rules are more specific."""
    qapp.setStyleSheet(stylesheet(palette))
    enabled, disabled = QPushButton("Bouton"), QPushButton("Bouton")
    for button in (enabled, disabled):
        button.setObjectName(kind)
    disabled.setEnabled(False)
    frame = card(enabled, disabled)
    frame.resize(300, 200)
    frame.show()
    qapp.processEvents()

    on = enabled.grab().toImage().pixelColor(8, enabled.height() // 2).name()
    off = disabled.grab().toImage().pixelColor(8, disabled.height() // 2).name()
    assert off != on
    assert off == palette.background.lower()
    frame.close()
    qapp.setStyleSheet("")


@pytest.mark.parametrize("palette", [LIGHT, DARK], ids=["light", "dark"])
def test_an_empty_checkbox_is_visible(qapp: QApplication, palette: Palette) -> None:
    """An unticked box shows its outline; a ticked one is filled (lab of 09 d)."""
    from PySide6.QtWidgets import QCheckBox

    qapp.setStyleSheet(stylesheet(palette))
    from PySide6.QtCore import Qt

    empty, ticked = QCheckBox("a"), QCheckBox("b")
    empty.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the focused look has its own test
    ticked.setChecked(True)
    frame = card(empty, ticked)
    frame.show()
    qapp.processEvents()

    def colours(box: QCheckBox) -> set[str]:
        image = box.grab().toImage()
        return {
            image.pixelColor(x, y).name()
            for x in range(min(22, image.width()))
            for y in range(image.height())
        }

    assert palette.muted.lower() in colours(empty)
    assert palette.accent_button.lower() in colours(ticked)
    frame.close()
    qapp.setStyleSheet("")


@pytest.mark.parametrize("palette", [LIGHT, DARK], ids=["light", "dark"])
def test_a_focused_unticked_box_is_not_coloured(qapp: QApplication, palette: Palette) -> None:
    """After a click the box keeps the focus: unticked, it must not look ticked (lab of 09 d)."""
    from PySide6.QtWidgets import QCheckBox, QRadioButton

    qapp.setStyleSheet(stylesheet(palette))
    box, radio = QCheckBox("Fichiers supprimés seulement"), QRadioButton("Ailleurs")
    frame = card(box, radio)
    frame.show()
    frame.activateWindow()
    qapp.processEvents()
    for widget in (box, radio):
        widget.setFocus()
        qapp.processEvents()
        assert widget.hasFocus()
        image = widget.grab().toImage()
        seen = {
            image.pixelColor(x, y).name()
            for x in range(image.width())
            for y in range(image.height())
        }
        assert palette.accent.lower() not in seen
        assert palette.accent_button.lower() not in seen
        assert palette.text.lower() in seen  # the focus is still shown, in a neutral colour
    frame.close()
    qapp.setStyleSheet("")


def test_the_tick_images_ship_with_the_application() -> None:
    from syncforge.interfaces.desktop import theme

    for path in (theme._CHECK, theme._PARTIAL):  # pyright: ignore[reportPrivateUsage]
        assert Path(path).is_file() and path in stylesheet(LIGHT)


def test_the_outcome_of_a_check_and_of_a_clean_up() -> None:
    from syncforge.application.drives import CheckOutcome, CleanupOutcome

    many = CheckOutcome("KEY", 3, tuple(f"f{i}" for i in range(11)), ("m",), 2, 9, False, None)
    lines = texts.check_outcome(many).splitlines()
    assert lines[0] == "Vérification de « KEY » terminée : 3 copies relues et intactes."
    assert lines[1].startswith("12 copies abîmées ou manquantes : elles ne servent plus.")
    assert "  f0 : abîmée" in lines and "  … et 2 autres" in lines
    assert lines[-1].startswith("2 fichiers modifiés sur le support")
    healthy = CheckOutcome("KEY", 1, (), (), 0, 9, False, "disque plein")
    assert texts.check_outcome(healthy).splitlines() == [
        "Vérification de « KEY » terminée : 1 copie relue et intacte.",
        "Aucune copie abîmée ni manquante. Rien n'a été modifié sur le support.",
        "Fichiers de récupération : disque plein",
    ]
    stopped = CheckOutcome("KEY", 0, (), (), 0, 0, True, None)
    assert texts.check_outcome(stopped) == (
        "Vérification de « KEY » arrêtée : 0 copie relue et intacte jusque-là."
    )
    cleaned = CleanupOutcome("KEY", 1, 2048, (("a.txt", "protégée"),), (("b.txt", "base"),), None)
    assert texts.cleanup_outcome(cleaned).splitlines() == [
        "Nettoyage de « KEY » : 1 ancienne version supprimée, 2,0 Ko libérés.",
        "1 version gardée :",
        "  a.txt : protégée",
        "1 version supprimée du support mais pas notée dans le catalogue :",
        "  b.txt : base",
    ]
    assert texts.period(timedelta(days=30)) == "chaque mois"
