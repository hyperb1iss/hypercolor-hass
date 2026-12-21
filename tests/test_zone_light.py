from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers.state import async_reproduce_state
from pytest_homeassistant_custom_component.common import MockConfigEntry

from tests.support import hypercolor_payloads as payloads
from tests.support.client import ClientCall, record_zone_writes
from tests.support.hass import first_state, setup_entry
from tests.support.hypercolor_daemon import FakeHypercolorDaemon
from tests.support.hypercolor_payloads import PRIMARY_LAYER_ID, PRIMARY_ZONE_ID, SOLID_COLOR_ID
from tests.support.wire import JsonObject

pytest_plugins = ("tests.support.fixtures",)
pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

PURPLE = (128, 0, 128)
APPLY_PURPLE: ClientCall = (
    "apply_effect",
    (SOLID_COLOR_ID,),
    {"controls": {"color": "#800080"}, "zone": PRIMARY_ZONE_ID},
)
APPLY_DIM_PURPLE: ClientCall = (
    "apply_effect",
    (SOLID_COLOR_ID,),
    {**APPLY_PURPLE[2], "brightness": 0.502, "enabled": True},
)
APPLY_MAGENTA: ClientCall = (
    "apply_effect",
    (SOLID_COLOR_ID,),
    {"controls": {"color": "#ff00ff"}, "zone": PRIMARY_ZONE_ID},
)
PATCH_PURPLE: ClientCall = (
    "patch_layer_controls",
    (PRIMARY_ZONE_ID, PRIMARY_LAYER_ID, {"color": "#800080"}),
    {},
)
SET_HALF_BRIGHTNESS: ClientCall = (
    "update_zone",
    (PRIMARY_ZONE_ID,),
    {"brightness": 0.502, "enabled": None},
)

RED = {"kind": "color_linear", "value": {"r": 1.0, "g": 0.0, "b": 0.0, "a": 1.0}}
LINEAR_PURPLE = {
    "kind": "color_linear",
    "value": {"r": 0.21586052, "g": 0.0, "b": 0.21586052, "a": 1.0},
}
SPLIT = {"kind": "enum", "value": "Vertical Split"}

# Where Home Assistant and the integration complain about a light's state. Any
# other logger can warn about the machine instead, such as asyncio on a slow one.
_LIGHT_LOGGERS = (
    "custom_components.hypercolor",
    "homeassistant.components.light",
    "homeassistant.helpers.entity",
)

type ZoneState = Callable[[list[JsonObject]], Awaitable[State]]


def _layer(effect_id: str, **controls: JsonObject) -> JsonObject:
    return {
        "id": PRIMARY_LAYER_ID,
        "source": {"type": "effect", "effect_id": effect_id, "controls": controls},
        "enabled": True,
    }


def _solid(color: JsonObject | None = None) -> JsonObject:
    return _layer(SOLID_COLOR_ID, **({} if color is None else {"color": color}))


def _overlay(layer: JsonObject) -> JsonObject:
    return {
        **layer,
        "id": "2f8c9e30-4d5b-4f70-8b12-c3d4e5f60718",
        "scope": {"outputs": ["keyboard"]},
    }


@pytest.fixture
async def zone_state(
    hass: HomeAssistant,
    fake_daemon: FakeHypercolorDaemon,
    caplog: pytest.LogCaptureFixture,
) -> AsyncIterator[ZoneState]:
    """Set up a half-bright Theater zone with the given layers and read its light."""
    entries: list[MockConfigEntry] = []

    async def setup(layers: list[JsonObject]) -> State:
        theater = payloads.zone("", {}, None, brightness=0.502)
        theater.update(id="zone-theater", name="Theater", role="custom", layers=layers)
        fake_daemon.extra_zones.append(theater)
        entries.append(await setup_entry(hass, port=fake_daemon.port))
        return _zone_light(hass, "zone-theater")

    yield setup

    for entry in entries:
        assert await hass.config_entries.async_unload(entry.entry_id)
    warnings = [
        record.getMessage()
        for record in caplog.get_records("call")
        if record.levelno >= logging.WARNING and record.name.startswith(_LIGHT_LOGGERS)
    ]
    assert warnings == []


@pytest.mark.parametrize(
    ("enabled", "data", "expected"),
    [
        pytest.param(
            False,
            {"effect": "Rainbow"},
            [("apply_effect", ("rainbow",), {"zone": PRIMARY_ZONE_ID})],
            id="effect-on-an-off-zone",
        ),
        pytest.param(
            False,
            {"effect": "Rainbow", "brightness": 128},
            [
                (
                    "apply_effect",
                    ("rainbow",),
                    {
                        "zone": PRIMARY_ZONE_ID,
                        "controls": None,
                        "brightness": 0.502,
                        "enabled": True,
                    },
                ),
            ],
            id="effect-and-brightness-on-an-off-zone",
        ),
        pytest.param(
            True,
            {"effect": "Rainbow"},
            [("apply_effect", ("rainbow",), {"zone": PRIMARY_ZONE_ID})],
            id="effect",
        ),
        pytest.param(
            True,
            {"brightness": 128},
            [SET_HALF_BRIGHTNESS],
            id="brightness",
        ),
        pytest.param(
            False,
            {"brightness": 128},
            [("update_zone", (PRIMARY_ZONE_ID,), {"brightness": 0.502, "enabled": True})],
            id="brightness-on-an-off-zone",
        ),
        pytest.param(
            False,
            {},
            [("update_zone", (PRIMARY_ZONE_ID,), {"brightness": None, "enabled": True})],
            id="plain-on",
        ),
        pytest.param(True, {}, [], id="plain-on-while-on"),
    ],
)
async def test_turn_on_sends_only_what_it_was_asked_for(
    hass: HomeAssistant,
    fake_daemon: FakeHypercolorDaemon,
    enabled: bool,
    data: dict[str, Any],
    expected: list[ClientCall],
) -> None:
    fake_daemon.zone_enabled = enabled
    entry = await setup_entry(hass, port=fake_daemon.port)
    calls = record_zone_writes(entry)

    await _turn_on(hass, **data)

    assert calls == expected
    zone = _zone_light(hass)
    assert zone.state == "on"
    assert zone.attributes["effect"] == "Rainbow"
    assert zone.attributes["color_mode"] == "brightness"
    assert zone.attributes["rgb_color"] is None
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("running", "data", "expected"),
    [
        pytest.param("rainbow", {"rgb_color": PURPLE}, [APPLY_PURPLE], id="color"),
        pytest.param("rainbow", {"color_name": "purple"}, [APPLY_PURPLE], id="color-name"),
        pytest.param("rainbow", {"hs_color": (300, 100)}, [APPLY_MAGENTA], id="color-wheel"),
        pytest.param(
            "rainbow",
            {"rgb_color": PURPLE, "brightness": 128},
            [APPLY_DIM_PURPLE],
            id="color-and-brightness",
        ),
        pytest.param(
            SOLID_COLOR_ID, {"rgb_color": PURPLE}, [PATCH_PURPLE], id="color-while-solid"
        ),
        pytest.param(
            SOLID_COLOR_ID,
            {"rgb_color": PURPLE, "brightness": 128},
            [APPLY_DIM_PURPLE],
            id="color-and-brightness-while-solid",
        ),
        pytest.param(
            "rainbow",
            {"rgb_color": PURPLE, "effect": "Solid Color"},
            [APPLY_PURPLE],
            id="color-and-solid-color",
        ),
        pytest.param("", {"rgb_color": PURPLE}, [APPLY_PURPLE], id="color-on-an-empty-zone"),
    ],
)
async def test_turn_on_with_a_color_fills_the_zone(
    hass: HomeAssistant,
    fake_daemon: FakeHypercolorDaemon,
    running: str,
    data: dict[str, Any],
    expected: list[ClientCall],
) -> None:
    fake_daemon.active_effect_id = running
    entry = await setup_entry(hass, port=fake_daemon.port)
    calls = record_zone_writes(entry)

    await _turn_on(hass, **data)

    assert calls == expected
    zone = _zone_light(hass)
    assert zone.state == "on"
    assert zone.attributes["effect"] == "Solid Color"
    assert zone.attributes["color_mode"] == "rgb"
    assert zone.attributes["rgb_color"] == ((255, 0, 255) if "hs_color" in data else PURPLE)
    assert zone.attributes["brightness"] == data.get("brightness", 255)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("running", ["rainbow", SOLID_COLOR_ID])
@pytest.mark.parametrize("brightness", [None, 128])
async def test_an_off_zone_comes_on_in_the_color_it_was_asked_for(
    hass: HomeAssistant,
    fake_daemon: FakeHypercolorDaemon,
    running: str,
    brightness: int | None,
) -> None:
    fake_daemon.active_effect_id = running
    fake_daemon.zone_enabled = False
    entry = await setup_entry(hass, port=fake_daemon.port)
    calls = record_zone_writes(entry)
    off = _zone_light(hass)
    assert off.state == "off"
    assert off.attributes["color_mode"] is None
    assert off.attributes["rgb_color"] is None

    if brightness is None:
        await _turn_on(hass, rgb_color=PURPLE)
        assert calls == [APPLY_PURPLE]
    else:
        await _turn_on(hass, rgb_color=PURPLE, brightness=brightness)
        assert calls == [APPLY_DIM_PURPLE]

    zone = _zone_light(hass)
    assert zone.state == "on"
    assert zone.attributes["rgb_color"] == PURPLE
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_an_effect_wins_over_a_color_sent_with_it(
    hass: HomeAssistant,
    fake_daemon: FakeHypercolorDaemon,
) -> None:
    fake_daemon.active_effect_id = SOLID_COLOR_ID
    entry = await setup_entry(hass, port=fake_daemon.port)
    calls = record_zone_writes(entry)

    await _turn_on(hass, effect="Rainbow", rgb_color=PURPLE)

    assert calls == [("apply_effect", ("rainbow",), {"zone": PRIMARY_ZONE_ID})]
    assert _zone_light(hass).attributes["rgb_color"] is None
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_dimming_a_solid_zone_leaves_its_color_alone(
    hass: HomeAssistant,
    fake_daemon: FakeHypercolorDaemon,
) -> None:
    entry = await setup_entry(hass, port=fake_daemon.port)
    await _turn_on(hass, rgb_color=PURPLE)
    calls = record_zone_writes(entry)

    await _turn_on(hass, brightness=128)

    assert calls == [SET_HALF_BRIGHTNESS]
    zone = _zone_light(hass)
    assert zone.attributes["rgb_color"] == PURPLE
    assert zone.attributes["brightness"] == 128
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_dragging_the_color_wheel_loads_the_effect_once(
    hass: HomeAssistant,
    fake_daemon: FakeHypercolorDaemon,
) -> None:
    entry = await setup_entry(hass, port=fake_daemon.port)
    calls = record_zone_writes(entry)

    for rgb_color in ((255, 0, 0), (255, 128, 0), (255, 255, 0)):
        await _turn_on(hass, rgb_color=rgb_color)

    assert [call[0] for call in calls] == [
        "apply_effect",
        "patch_layer_controls",
        "patch_layer_controls",
    ]
    assert _zone_light(hass).attributes["rgb_color"] == (255, 255, 0)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_a_color_lands_on_a_zone_that_shows_a_locked_scene(
    hass: HomeAssistant,
    fake_daemon: FakeHypercolorDaemon,
) -> None:
    entry = await setup_entry(hass, port=fake_daemon.port)
    await _turn_on(hass, rgb_color=(255, 0, 0))
    fake_daemon.zone_locked = True
    calls = record_zone_writes(entry)

    for rgb_color in (PURPLE, (255, 255, 0)):
        await _turn_on(hass, rgb_color=rgb_color)

    assert [call[0] for call in calls] == [
        "patch_layer_controls",
        "apply_effect",
        "patch_layer_controls",
    ]
    assert calls[1] == APPLY_PURPLE
    assert _zone_light(hass).attributes["rgb_color"] == (255, 255, 0)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_colors_come_back_exactly_as_they_were_sent(
    hass: HomeAssistant,
    fake_daemon: FakeHypercolorDaemon,
) -> None:
    entry = await setup_entry(hass, port=fake_daemon.port)

    for rgb_color in (
        (0, 0, 0),
        (1, 0, 0),
        (1, 2, 3),
        (10, 11, 12),
        (17, 5, 30),
        (64, 32, 16),
        (127, 128, 129),
        (225, 53, 255),
        (128, 255, 234),
        (254, 253, 252),
        (255, 255, 255),
    ):
        await _turn_on(hass, rgb_color=rgb_color)
        assert _zone_light(hass).attributes["rgb_color"] == rgb_color

    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("captured", "since"),
    [
        ({"rgb_color": PURPLE, "brightness": 128}, {"effect": "Rainbow", "brightness": 255}),
        ({"rgb_color": PURPLE, "brightness": 128}, {"rgb_color": (0, 255, 0)}),
        ({"effect": "Rainbow", "brightness": 128}, {"rgb_color": PURPLE, "brightness": 255}),
    ],
    ids=["solid-over-an-effect", "solid-over-another-color", "effect-over-a-color"],
)
async def test_a_home_assistant_scene_restores_the_zone_it_captured(
    hass: HomeAssistant,
    fake_daemon: FakeHypercolorDaemon,
    captured: dict[str, Any],
    since: dict[str, Any],
) -> None:
    """A scene of a solid zone sends back its effect name and its color together."""
    entry = await setup_entry(hass, port=fake_daemon.port)
    await _turn_on(hass, **captured)
    before = _zone_light(hass)
    await _turn_on(hass, **since)

    await async_reproduce_state(hass, [before])

    after = _zone_light(hass)
    for attribute in ("effect", "color_mode", "rgb_color", "brightness"):
        assert after.attributes[attribute] == before.attributes[attribute]
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("layers", "effect", "color_mode", "rgb_color"),
    [
        pytest.param([_solid(RED)], "Solid Color", "rgb", (255, 0, 0), id="solid"),
        pytest.param([_solid(LINEAR_PURPLE)], "Solid Color", "rgb", PURPLE, id="solid-mid-tone"),
        pytest.param([_solid()], "Solid Color", "rgb", (255, 255, 255), id="solid-by-default"),
        pytest.param(
            [_solid(RED), _overlay(_layer("rainbow"))],
            "Solid Color",
            "rgb",
            (255, 0, 0),
            id="overlay-above-a-solid-base",
        ),
        pytest.param([_layer("rainbow")], "Rainbow", "brightness", None, id="effect"),
        pytest.param(
            [_layer("rainbow", color=RED)], "Rainbow", "brightness", None, id="effect-with-a-color"
        ),
        pytest.param(
            [_layer("rainbow"), _overlay(_solid(RED))],
            "Rainbow",
            "brightness",
            None,
            id="solid-overlay-above-an-effect",
        ),
        pytest.param(
            [_layer(SOLID_COLOR_ID, color=RED, pattern=SPLIT)],
            "Solid Color",
            "brightness",
            None,
            id="two-color-pattern",
        ),
    ],
)
async def test_zone_reports_a_color_exactly_while_it_shows_one(
    zone_state: ZoneState,
    layers: list[JsonObject],
    effect: str,
    color_mode: str,
    rgb_color: tuple[int, int, int] | None,
) -> None:
    zone = await zone_state(layers)

    assert zone.state == "on"
    assert zone.attributes["supported_color_modes"] == ["rgb"]
    assert zone.attributes["effect"] == effect
    assert zone.attributes["color_mode"] == color_mode
    assert zone.attributes["rgb_color"] == rgb_color
    assert zone.attributes["brightness"] == 128


async def test_a_lit_zone_with_no_effect_has_no_color_and_no_warnings(
    zone_state: ZoneState,
) -> None:
    zone = await zone_state([])

    assert zone.state == "on"
    assert zone.attributes["supported_color_modes"] == ["rgb"]
    assert zone.attributes["effect"] is None
    assert zone.attributes["color_mode"] == "unknown"
    assert zone.attributes["rgb_color"] is None


async def test_a_color_replaces_a_two_color_pattern(
    hass: HomeAssistant,
    fake_daemon: FakeHypercolorDaemon,
) -> None:
    fake_daemon.active_effect_id = SOLID_COLOR_ID
    fake_daemon.control_values = {"color": RED, "pattern": SPLIT}
    entry = await setup_entry(hass, port=fake_daemon.port)
    calls = record_zone_writes(entry)

    await _turn_on(hass, rgb_color=PURPLE)

    assert calls == [APPLY_PURPLE]
    assert _zone_light(hass).attributes["rgb_color"] == PURPLE
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("running", ["rainbow", SOLID_COLOR_ID, ""])
async def test_a_daemon_without_solid_color_leaves_the_light_without_color(
    hass: HomeAssistant,
    fake_daemon: FakeHypercolorDaemon,
    running: str,
) -> None:
    fake_daemon.active_effect_id = running
    fake_daemon.effects[:] = [
        effect for effect in fake_daemon.effects if effect["id"] != SOLID_COLOR_ID
    ]
    entry = await setup_entry(hass, port=fake_daemon.port)
    calls = record_zone_writes(entry)

    zone = _zone_light(hass)
    assert zone.state == "on"
    assert zone.attributes["supported_color_modes"] == ["brightness"]
    assert zone.attributes["color_mode"] == "brightness"
    assert zone.attributes["brightness"] == 255
    assert "rgb_color" not in zone.attributes

    await _turn_on(hass, rgb_color=PURPLE, brightness=128)

    assert calls == [SET_HALF_BRIGHTNESS]
    assert await hass.config_entries.async_unload(entry.entry_id)


def _zone_light(hass: HomeAssistant, zone_id: str = PRIMARY_ZONE_ID) -> State:
    return first_state(hass, "light", lambda state: state.attributes.get("zone_id") == zone_id)


async def _turn_on(hass: HomeAssistant, **data: Any) -> None:
    await hass.services.async_call(
        "light",
        "turn_on",
        {"entity_id": _zone_light(hass).entity_id, **data},
        blocking=True,
    )


async def test_composed_color_fill_reads_back_srgb(zone_state: ZoneState) -> None:
    layer = {
        "id": PRIMARY_LAYER_ID,
        "source": {"type": "color_fill", "rgba": [0.21586052, 0.0, 0.21586052, 1.0]},
    }
    zone = await zone_state([layer, _overlay(_solid(RED))])
    assert zone.attributes["color_mode"] == "rgb"
    assert zone.attributes["rgb_color"] == PURPLE
    assert zone.attributes.get("effect") is None
