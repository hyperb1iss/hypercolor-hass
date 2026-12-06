from __future__ import annotations

from homeassistant.components.camera import async_get_image
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.hypercolor.const import DOMAIN
from tests.support.hass import activate_entry, first_state, setup_entry
from tests.support.hypercolor_daemon import FakeHypercolorDaemon

pytest_plugins = ("tests.support.fixtures",)

ZONE_ID = "019efd66-8967-7cc3-9a61-2c13f8450945"


async def test_each_zone_gets_a_preview_camera_its_light_points_at(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_daemon: FakeHypercolorDaemon,
) -> None:
    fake_daemon.zone_id = ZONE_ID
    entry = await setup_entry(hass, port=fake_daemon.port)

    entity_registry = er.async_get(hass)
    camera_id = entity_registry.async_get_entity_id(
        "camera", DOMAIN, f"srv_e2e:zone:{ZONE_ID}:preview"
    )
    assert camera_id is not None
    registered = entity_registry.async_get(camera_id)
    assert registered is not None
    assert registered.entity_category is EntityCategory.DIAGNOSTIC
    assert registered.disabled is False
    camera = hass.states.get(camera_id)
    assert camera is not None
    assert camera.attributes["friendly_name"].endswith("Default zone preview")
    zone = first_state(hass, "light", lambda state: state.attributes.get("zone_id") == ZONE_ID)
    assert zone.attributes["preview_entity"] == camera_id
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_preview_camera_streams_from_the_daemon_only_when_looked_at(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_daemon: FakeHypercolorDaemon,
) -> None:
    fake_daemon.zone_id = ZONE_ID
    entry = await setup_entry(hass, port=fake_daemon.port)
    camera = first_state(hass, "camera", lambda state: True)

    previews = entry.runtime_data.previews
    assert fake_daemon.preview_subscriptions == []
    assert previews.running is False

    image = await async_get_image(hass, camera.entity_id)

    assert image.content == fake_daemon.preview_frame
    assert image.content_type == "image/jpeg"
    assert fake_daemon.preview_subscriptions == [
        {"fps": 5, "format": "jpeg", "width": 480, "zones": [ZONE_ID]},
    ]
    assert previews.running is True

    assert await hass.config_entries.async_unload(entry.entry_id)

    assert previews.running is False


async def test_zone_light_follows_its_camera_through_the_registry(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_daemon: FakeHypercolorDaemon,
) -> None:
    fake_daemon.zone_id = ZONE_ID
    entry = await setup_entry(hass, port=fake_daemon.port)
    entity_registry = er.async_get(hass)
    camera_id = entity_registry.async_get_entity_id(
        "camera", DOMAIN, f"srv_e2e:zone:{ZONE_ID}:preview"
    )
    assert camera_id is not None

    entity_registry.async_update_entity(camera_id, new_entity_id="camera.studio_live")
    await hass.async_block_till_done()

    zone = first_state(hass, "light", lambda state: state.attributes.get("zone_id") == ZONE_ID)
    assert zone.attributes["preview_entity"] == "camera.studio_live"

    entity_registry.async_remove("camera.studio_live")
    await hass.async_block_till_done()

    zone = first_state(hass, "light", lambda state: state.attributes.get("zone_id") == ZONE_ID)
    assert zone.attributes["preview_entity"] is None
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_zone_light_has_no_preview_once_its_camera_is_disabled(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_daemon: FakeHypercolorDaemon,
) -> None:
    fake_daemon.zone_id = ZONE_ID
    entry = await setup_entry(hass, port=fake_daemon.port)
    entity_registry = er.async_get(hass)
    camera_id = entity_registry.async_get_entity_id(
        "camera", DOMAIN, f"srv_e2e:zone:{ZONE_ID}:preview"
    )
    assert camera_id is not None
    assert await hass.config_entries.async_unload(entry.entry_id)

    entity_registry.async_update_entity(camera_id, disabled_by=er.RegistryEntryDisabler.USER)
    await activate_entry(hass, entry)

    zone = first_state(hass, "light", lambda state: state.attributes.get("zone_id") == ZONE_ID)
    assert zone.attributes["preview_entity"] is None
    assert entity_registry.async_get(camera_id) is not None
    assert await hass.config_entries.async_unload(entry.entry_id)
