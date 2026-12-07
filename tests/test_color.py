from __future__ import annotations

import struct
import uuid

import pytest

from custom_components.hypercolor.color import (
    SOLID_COLOR_EFFECT_ID,
    linear_to_rgb,
    rgb_to_hex,
)


def test_every_srgb_level_survives_the_daemons_linear_floats() -> None:
    for level in range(256):
        stored = _stored(level)
        assert linear_to_rgb({"r": stored, "g": 0.0, "b": 1.0, "a": 1.0}) == (level, 0, 255)


def test_colors_outside_the_displayable_range_are_clamped() -> None:
    assert linear_to_rgb({"r": -0.5, "g": 4.0, "b": 0, "a": 1.0}) == (0, 255, 0)


@pytest.mark.parametrize("value", [None, "#ff0000", {}, {"r": 1.0, "g": 1.0}, {"r": "1"}])
def test_anything_but_linear_channels_is_no_color(value: object) -> None:
    assert linear_to_rgb(value) is None


def test_rgb_to_hex_pads_dark_channels() -> None:
    assert rgb_to_hex((1, 0, 15)) == "#01000f"


def test_solid_color_id_is_the_one_the_daemon_derives() -> None:
    """The daemon hashes ``hypercolor:builtin:<name>`` into a version 4 UUID."""
    digest = 0x6C6269F07BB014D98D4F12837EC63B8A
    for byte in b"hypercolor:builtin:solid_color":
        digest = (digest ^ byte) * 0x1000000001B3 % 2**128

    assert str(uuid.UUID(int=digest, version=4)) == SOLID_COLOR_EFFECT_ID


def _stored(level: int) -> float:
    """One sRGB level as the daemon keeps it: linear light in a 32-bit float."""
    encoded = level / 255
    linear = encoded / 12.92 if encoded <= 0.04045 else ((encoded + 0.055) / 1.055) ** 2.4
    return struct.unpack("<f", struct.pack("<f", linear))[0]
