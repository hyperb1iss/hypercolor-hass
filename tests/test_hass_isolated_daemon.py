"""Mutating integration test. Launch only through tests/run_isolated_daemon.sh."""

from __future__ import annotations

import os
from typing import Any

import pytest
from aiohttp import ClientSession
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar, entity_registry as er

from custom_components.hypercolor.const import DOMAIN
from tests.support.hass import setup_entry


async def api(client: ClientSession, method: str, path: str, **data: Any) -> dict[str, Any]:
    async with client.request(method, f"/api/v1/{path}", json=data or None) as response:
        assert response.ok, await response.text()
        return (await response.json())["data"]


async def seed_zone(client: ClientSession, name: str, *, enabled: bool = True) -> str:
    zone = await api(client, "POST", "scene/zones", name=name)
    await api(
        client,
        "POST",
        "effects/Solid%20Color/apply",
        zone=zone["id"],
        brightness=0.2,
        enabled=enabled,
    )
    return zone["id"]


async def look(hass: HomeAssistant, service: str, **data: Any) -> dict[str, Any]:
    report = await hass.services.async_call(
        DOMAIN, service, data, blocking=True, return_response=True
    )
    assert report is not None
    await hass.async_block_till_done()
    return report


def zone_state(scene: dict[str, Any], zone_id: str) -> dict[str, Any]:
    return next(zone for zone in scene["zones"] if zone["id"] == zone_id)


async def assign_area(hass: HomeAssistant, zones: set[str]) -> tuple[str, dict[str, str]]:
    area = ar.async_get(hass).async_create("Den")
    entities = {
        state.attributes["zone_id"]: state.entity_id
        for state in hass.states.async_all("light")
        if state.attributes.get("zone_id") in zones
    }
    assert set(entities) == zones
    for entity in entities.values():
        er.async_get(hass).async_update_entity(entity, area_id=area.id)
    await hass.async_block_till_done()
    return area.id, entities


def assert_rgb(hass: HomeAssistant, entity_id: str, expected: tuple[int, int, int]) -> None:
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.attributes["rgb_color"] == expected


async def turn_on(hass: HomeAssistant, entity_id: str, **data: Any) -> None:
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": entity_id, **data}, blocking=True
    )
    await hass.async_block_till_done()


async def check_full_restore(
    hass: HomeAssistant, client: ClientSession, args: dict[str, Any]
) -> None:
    before = await api(client, "GET", "scene")
    original_ids = {item["id"] for item in (await api(client, "GET", "scenes"))["items"]}
    applied = await look(hass, "apply_look", **args)
    temporary_ids = {t["scene_id"] for t in applied["targets"]}
    assert len(temporary_ids) == 1
    assert temporary_ids.isdisjoint(original_ids)
    restored = await look(hass, "restore_look", name=args["remember_as"])
    assert all(t["status"] == "sent" for t in restored["targets"]), restored
    after = await api(client, "GET", "scene")
    assert after["zones"] == before["zones"]
    assert {item["id"] for item in (await api(client, "GET", "scenes"))["items"]} == original_ids


@pytest.mark.e2e
@pytest.mark.skipif(
    "HYPERCOLOR_HASS_ISOLATED_CONFIG" not in os.environ,
    reason="run tests/run_isolated_daemon.sh to start a disposable daemon",
)
async def test_preview_apply_and_restore_preserves_manual_change(
    hass: HomeAssistant, enable_custom_integrations: None, socket_enabled: None
) -> None:
    port = int(os.environ["HYPERCOLOR_HASS_ISOLATED_PORT"])
    async with ClientSession(base_url=f"http://127.0.0.1:{port}") as client:
        system = await api(client, "GET", "system")
        assert system["status"]["config_path"] == os.environ["HYPERCOLOR_HASS_ISOLATED_CONFIG"]
        await api(client, "PATCH", "output", power="running")
        library = await seed_zone(client, "Library")
        hall = await seed_zone(client, "Hall", enabled=False)
        await api(
            client,
            "POST",
            f"scene/zones/{hall}/layers",
            source={"type": "color_fill", "rgba": [1.0, 0.0, 0.5, 1.0]},
            name="Magenta wash",
            opacity=0.35,
        )
        entry = await setup_entry(hass, port=port)
        try:
            area_id, entities = await assign_area(hass, {library, hall})

            seeded = await api(client, "GET", "scene")
            await turn_on(hass, entities[library], rgb_color=(30, 25, 220), brightness=88)
            assert_rgb(hass, entities[library], (30, 25, 220))
            before = await api(client, "GET", "scene")
            assert before["revision"] == seeded["revision"] + 1
            assert zone_state(before, library)["brightness"] == pytest.approx(88 / 255, abs=0.003)

            args = {
                "look": "ember",
                "area_id": area_id,
                "mode": "static",
                "remember_as": "Evening",
            }
            plan = await look(hass, "apply_look", preview=True, **args)
            assert {t["entity_id"] for t in plan["targets"]} == set(entities.values())
            assert all(t["status"] == "planned" for t in plan["targets"]), plan
            assert await api(client, "GET", "scene") == before

            await check_full_restore(hass, client, args)
            before = await api(client, "GET", "scene")
            result = await look(hass, "apply_look", **args)
            assert set(result["remembered"]) == set(entities.values()), result
            applied = await api(client, "GET", "scene")
            # One scene save and one activation cover both zones.
            assert applied["revision"] == before["revision"] + 2
            assert (
                zone_state(applied, hall)["scene"]["id"] != zone_state(before, hall)["scene"]["id"]
            )
            assert zone_state(applied, hall)["scene"] == zone_state(applied, library)["scene"]
            for zone, entity_id in entities.items():
                assert_rgb(hass, entity_id, (255, 171, 83))
                assert zone_state(applied, zone)["enabled"]
                assert zone_state(applied, zone)["brightness"] == pytest.approx(0.55, abs=0.003)

            await turn_on(hass, entities[library], brightness=33)
            restored = await look(hass, "restore_look", name="Evening")
            targets = {t["entity_id"]: t for t in restored["targets"]}
            assert targets[entities[library]]["status"] == "skipped"
            assert targets[entities[library]]["reason"] == "changed"
            assert targets[entities[library]]["scene_retained"]
            assert targets[entities[hall]]["status"] == "sent"
            after = await api(client, "GET", "scene")
            assert zone_state(after, library)["scene"] == zone_state(applied, library)["scene"]
            assert zone_state(after, library)["brightness"] == pytest.approx(33 / 255, abs=0.003)
            assert zone_state(after, hall) == zone_state(before, hall)
        finally:
            assert await hass.config_entries.async_unload(entry.entry_id)
