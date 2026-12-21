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


async def seed_zone(client: ClientSession, name: str) -> str:
    zone = await api(client, "POST", "scene/zones", name=name)
    await api(
        client,
        "POST",
        "effects/Solid%20Color/apply",
        zone=zone["id"],
        brightness=0.2,
        enabled=True,
    )
    return zone["id"]


async def look(hass: HomeAssistant, service: str, **data: Any) -> dict[str, Any]:
    report = await hass.services.async_call(
        DOMAIN, service, data, blocking=True, return_response=True
    )
    assert report is not None
    await hass.async_block_till_done()
    return report


def levels(scene: dict[str, Any]) -> dict[str, float]:
    return {zone["id"]: zone["brightness"] for zone in scene["zones"]}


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
        hall = await seed_zone(client, "Hall")
        entry = await setup_entry(hass, port=port)
        try:
            area = ar.async_get(hass).async_create("Den")
            entities = {
                state.attributes["zone_id"]: state.entity_id
                for state in hass.states.async_all("light")
                if state.attributes.get("zone_id") in {library, hall}
            }
            assert set(entities) == {library, hall}
            for entity in entities.values():
                er.async_get(hass).async_update_entity(entity, area_id=area.id)
            await hass.async_block_till_done()

            before = await api(client, "GET", "scene")
            args = {
                "look": "ember",
                "area_id": area.id,
                "mode": "static",
                "remember_as": "Evening",
            }
            plan = await look(hass, "apply_look", preview=True, **args)
            assert {t["entity_id"] for t in plan["targets"]} == set(entities.values())
            assert all(t["status"] == "planned" for t in plan["targets"])
            assert await api(client, "GET", "scene") == before

            result = await look(hass, "apply_look", **args)
            assert set(result["remembered"]) == set(entities.values())
            applied = await api(client, "GET", "scene")
            # Combining color, brightness and power costs exactly one revision per zone.
            assert applied["revision"] == before["revision"] + 2
            for zone, entity_id in entities.items():
                state = hass.states.get(entity_id)
                assert state is not None
                assert state.attributes["rgb_color"] == (255, 171, 83)
                assert levels(applied)[zone] == pytest.approx(0.55, abs=0.003)

            await hass.services.async_call(
                "light",
                "turn_on",
                {"entity_id": entities[library], "brightness": 33},
                blocking=True,
            )
            await hass.async_block_till_done()
            restored = await look(hass, "restore_look", name="Evening")
            targets = {t["entity_id"]: t for t in restored["targets"]}
            assert targets[entities[library]]["status"] == "skipped"
            assert targets[entities[library]]["reason"] == "changed"
            assert targets[entities[hall]]["status"] == "sent"
            after = levels(await api(client, "GET", "scene"))
            assert after[library] == pytest.approx(33 / 255, abs=0.003)
            assert after[hall] == pytest.approx(0.2, abs=0.003)
        finally:
            assert await hass.config_entries.async_unload(entry.entry_id)
