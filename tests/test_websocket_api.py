from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from homeassistant.core import HomeAssistant

from tests.support.hass import setup_entry
from tests.support.hypercolor_daemon import FakeHypercolorDaemon
from tests.support.hypercolor_payloads import HA_COVER_PATH, SOLID_COLOR_ID

pytest_plugins = ("tests.support.fixtures",)

type WsClientFactory = Callable[..., Awaitable[Any]]


async def test_catalog_lists_every_effect_for_a_non_admin_user(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_daemon: FakeHypercolorDaemon,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    entry = await setup_entry(hass, port=fake_daemon.port)
    client = await hass_ws_client(hass, hass_read_only_access_token)

    await client.send_json_auto_id({"type": "hypercolor/catalog"})
    response = await client.receive_json()

    assert response["success"] is True
    assert response["result"] == {
        "effects": [
            {
                "id": "rainbow",
                "name": "Rainbow",
                "category": "ambient",
                "tags": ["test"],
                "description": "Test rainbow",
                "audio_reactive": False,
                "cover": HA_COVER_PATH.format(effect_id="rainbow"),
            },
            {
                "id": SOLID_COLOR_ID,
                "name": "Solid Color",
                "category": "utility",
                "tags": ["test"],
                "description": "Test solid color",
                "audio_reactive": False,
                "cover": None,
            },
        ]
    }
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_catalog_names_match_the_lights_effect_list(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_daemon: FakeHypercolorDaemon,
    hass_ws_client: WsClientFactory,
) -> None:
    fake_daemon.effects[1]["name"] = "Rainbow"
    entry = await setup_entry(hass, port=fake_daemon.port)
    client = await hass_ws_client(hass)

    await client.send_json_auto_id({"type": "hypercolor/catalog", "entry_id": entry.entry_id})
    response = await client.receive_json()

    names = [effect["name"] for effect in response["result"]["effects"]]
    assert len(set(names)) == 2
    lights = [
        state for state in hass.states.async_all("light") if "effect_list" in state.attributes
    ]
    assert lights
    assert all(set(names) == set(light.attributes["effect_list"]) for light in lights)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_catalog_reports_an_entry_it_cannot_find(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_daemon: FakeHypercolorDaemon,
    hass_ws_client: WsClientFactory,
) -> None:
    entry = await setup_entry(hass, port=fake_daemon.port)
    client = await hass_ws_client(hass)

    await client.send_json_auto_id({"type": "hypercolor/catalog", "entry_id": "nope"})
    unknown = await client.receive_json()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await client.send_json_auto_id({"type": "hypercolor/catalog"})
    unloaded = await client.receive_json()

    assert unknown["success"] is False
    assert unknown["error"]["code"] == "not_found"
    assert unloaded["success"] is False
    assert unloaded["error"]["message"] == "No Hypercolor daemon is connected"
