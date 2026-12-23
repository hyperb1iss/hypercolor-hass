"""Home Assistant's 8-bit sRGB colors, and the daemon's color controls.

A color goes out as hex, which the client turns into linear light. The daemon
keeps linear light in 32-bit floats and reports it the same way:
``{"kind": "color_linear", "value": {"r": ..., "g": ..., "b": ..., "a": ...}}``.
"""

from __future__ import annotations

from typing import Any

from hypercolor.models import LayerScope, ZoneResource

from .models import ActiveEffect, control_scalar

type RgbColor = tuple[int, int, int]

# The daemon derives a built-in effect's id from its name, so this is the same
# on every install. Solid Color keeps it whether the daemon's native renderer
# or the bundled HTML version is the one in the catalog.
SOLID_COLOR_EFFECT_ID = "4a4da9e5-5c02-4434-afa7-09adc7034bb7"
SOLID_COLOR_CONTROL = "color"

_PATTERN_CONTROL = "pattern"
_PLAIN_PATTERN = "solid"


def solid_color(effect: ActiveEffect | None) -> RgbColor | None:
    """The one color an effect is showing, or None when it is not one color.

    Solid Color also draws splits, checkers and halos out of two or three
    colors. Those are patterns like any other effect's.
    """
    if effect is None or effect.id != SOLID_COLOR_EFFECT_ID:
        return None
    pattern = control_scalar(effect.control_value(_PATTERN_CONTROL))
    if isinstance(pattern, str) and pattern.casefold() != _PLAIN_PATTERN:
        return None
    return linear_to_rgb(control_scalar(effect.control_value(SOLID_COLOR_CONTROL)))


def zone_fill(zone: ZoneResource | None) -> RgbColor | None:
    """Read a composed color fill, ignoring disabled layers and scoped overlays."""
    if not zone:
        return None
    layers = [
        layer
        for layer in zone.layers
        if layer.enabled is not False and not isinstance(layer.scope, LayerScope)
    ]
    if len(layers) != 1:
        return None
    source = layers[0].source.additional_properties
    rgba = source.get("rgba")
    if source.get("type") != "color_fill" or not isinstance(rgba, list) or len(rgba) != 4:
        return None
    return linear_to_rgb({"r": rgba[0], "g": rgba[1], "b": rgba[2]})


def rgb_to_hex(rgb: RgbColor) -> str:
    red, green, blue = rgb
    return f"#{red:02x}{green:02x}{blue:02x}"


def linear_to_rgb(color: Any) -> RgbColor | None:
    """Encode linear-light channels as 8-bit sRGB, or None for anything else."""
    if not isinstance(color, dict):
        return None
    red, green, blue = (color.get(channel) for channel in ("r", "g", "b"))
    if not (
        isinstance(red, (int, float))
        and isinstance(green, (int, float))
        and isinstance(blue, (int, float))
    ):
        return None
    return _encode(red), _encode(green), _encode(blue)


def _encode(linear: float) -> int:
    level = min(max(linear, 0.0), 1.0)
    encoded = level * 12.92 if level <= 0.0031308 else 1.055 * level ** (1 / 2.4) - 0.055
    return round(encoded * 255)
