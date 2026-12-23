from __future__ import annotations

import os
from collections.abc import Awaitable, Callable

import pytest
from aiohttp.test_utils import TestClient
from homeassistant.components.camera import async_get_image
from homeassistant.core import HomeAssistant

from custom_components.hypercolor.color import zone_fill
from tests.support.hass import first_state, setup_entry


@pytest.mark.e2e
@pytest.mark.skipif(
    os.environ.get("HYPERCOLOR_HASS_REAL_E2E") != "1",
    reason="set HYPERCOLOR_HASS_REAL_E2E=1 to use a running local daemon",
)
async def test_real_daemon_config_entry_boots(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    socket_enabled: None,
) -> None:
    entry = await setup_entry(
        hass,
        host=os.environ.get("HYPERCOLOR_HOST", "127.0.0.1"),
        port=int(os.environ.get("HYPERCOLOR_PORT", "9420")),
    )

    master = first_state(hass, "light", lambda state: bool(state.attributes.get("effect_list")))
    assert master.state in {"on", "off"}
    assert master.attributes["effect_list"]
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.e2e
@pytest.mark.skipif(
    os.environ.get("HYPERCOLOR_HASS_REAL_E2E") != "1",
    reason="set HYPERCOLOR_HASS_REAL_E2E=1 to use a running local daemon",
)
async def test_real_daemon_zone_lights_carry_art_and_a_live_preview(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    socket_enabled: None,
    hass_client_no_auth: Callable[[], Awaitable[TestClient]],
) -> None:
    """Read-only: every request here is a GET or a preview subscription."""
    entry = await setup_entry(
        hass,
        host=os.environ.get("HYPERCOLOR_HOST", "127.0.0.1"),
        port=int(os.environ.get("HYPERCOLOR_PORT", "9420")),
    )
    client = await hass_client_no_auth()

    zones = [state for state in hass.states.async_all("light") if "zone_id" in state.attributes]
    assert zones
    for zone in zones:
        attributes = zone.attributes
        report = {
            "zone": attributes["friendly_name"],
            "effect": attributes.get("effect"),
            "category": attributes["effect_category"],
            "controls": len(attributes["effect_controls"]),
            "image": attributes["effect_image"],
            "preview": attributes["preview_entity"],
        }
        if (image := attributes["effect_image"]) is not None:
            response = await client.get(image)
            assert response.status == 200
            assert response.content_type.startswith("image/")
            report["image_bytes"] = len(await response.read())
        assert attributes["preview_entity"] is not None
        frame = await async_get_image(hass, attributes["preview_entity"], timeout=10)
        assert frame.content.startswith(b"\xff\xd8\xff")
        report["frame_bytes"] = len(frame.content)
        print(report)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.e2e
@pytest.mark.skipif(
    os.environ.get("HYPERCOLOR_HASS_REAL_E2E") != "1",
    reason="set HYPERCOLOR_HASS_REAL_E2E=1 to use a running local daemon",
)
async def test_real_daemon_zone_lights_offer_color(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    socket_enabled: None,
) -> None:
    """Read color from either a composed fill or the Solid Color effect."""
    entry = await setup_entry(
        hass,
        host=os.environ.get("HYPERCOLOR_HOST", "127.0.0.1"),
        port=int(os.environ.get("HYPERCOLOR_PORT", "9420")),
    )

    zones = [state for state in hass.states.async_all("light") if "zone_id" in state.attributes]
    assert zones
    for zone in zones:
        attributes = zone.attributes
        assert attributes["supported_color_modes"] == ["rgb"]
        assert (attributes["color_mode"] == "rgb") is (attributes["rgb_color"] is not None)
        if attributes["rgb_color"] is not None:
            source = entry.runtime_data.snapshot.state.zone(attributes["zone_id"])
            if (fill := zone_fill(source)) is not None:
                assert attributes["effect"] is None
                assert tuple(attributes["rgb_color"]) == fill
            else:
                assert attributes["effect"] == "Solid Color"
        print(
            {key: attributes[key] for key in ("effect", "color_mode", "rgb_color", "brightness")}
        )
    assert await hass.config_entries.async_unload(entry.entry_id)
