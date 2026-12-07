from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant, State

from tests.support.client import ClientCall, record_zone_writes
from tests.support.hass import first_state, setup_entry
from tests.support.hypercolor_daemon import FakeHypercolorDaemon
from tests.support.hypercolor_payloads import PRIMARY_ZONE_ID

pytest_plugins = ("tests.support.fixtures",)
pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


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
                ("update_zone", (PRIMARY_ZONE_ID,), {"brightness": 0.502, "enabled": None}),
                ("apply_effect", ("rainbow",), {"zone": PRIMARY_ZONE_ID}),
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
            [("update_zone", (PRIMARY_ZONE_ID,), {"brightness": 0.502, "enabled": None})],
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
    assert await hass.config_entries.async_unload(entry.entry_id)


def _zone_light(hass: HomeAssistant) -> State:
    return first_state(
        hass, "light", lambda state: state.attributes.get("zone_id") == PRIMARY_ZONE_ID
    )


async def _turn_on(hass: HomeAssistant, **data: Any) -> None:
    await hass.services.async_call(
        "light",
        "turn_on",
        {"entity_id": _zone_light(hass).entity_id, **data},
        blocking=True,
    )
