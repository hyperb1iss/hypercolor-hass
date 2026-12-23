from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
import voluptuous as vol
import yaml
from homeassistant.components.light import LightEntityFeature
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context, HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import (
    area_registry as ar,
    entity_registry as er,
    floor_registry as fr,
    llm,
)
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util.color import color_RGB_to_xy
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockUser,
    async_fire_time_changed,
)

from custom_components.hypercolor.const import DOMAIN
from custom_components.hypercolor.services import async_setup_services
from hypercolor.models import ComposedScene, ComposedZone, ComposeSceneRequest
from tests.support.hass import first_state, setup_entry
from tests.support.hypercolor_daemon import FakeHypercolorDaemon

pytest_plugins = ("tests.support.fixtures",)


def fixture(
    hass: HomeAssistant,
    name: str,
    role: str,
    mode: str = "rgb",
    *,
    area: str = "den",
    domain: str = "light",
    platform: str = "demo",
    **attrs: Any,
) -> str:
    entities = er.async_get(hass)
    entity = entities.async_get_or_create(domain, platform, name, suggested_object_id=name)
    entities.async_update_entity(entity.entity_id, area_id=area, labels={role})
    hass.states.async_set(entity.entity_id, "off", {"supported_color_modes": [mode], **attrs})
    return entity.entity_id


async def apply(hass: HomeAssistant, **data: Any) -> dict[str, Any]:
    context = data.pop("context", None)
    response = await hass.services.async_call(
        DOMAIN,
        "apply_look",
        {"look": "ember", **data},
        context=context,
        blocking=True,
        return_response=True,
    )
    assert response is not None
    return response


def by_entity(response: dict[str, Any]) -> dict[str, Any]:
    return {t["entity_id"]: t for t in response["targets"]}


@pytest.fixture
def house(hass: HomeAssistant) -> list[ServiceCall]:
    async_setup_services(hass)
    floor = fr.async_get(hass).async_create("Ground")
    areas = ar.async_get(hass)
    areas.async_create("Den", floor_id=floor.floor_id)
    areas.async_create("Study")
    calls: list[ServiceCall] = []

    async def record(call: ServiceCall) -> None:
        calls.append(call)
        if call.data["entity_id"] == "light.broken":
            raise HomeAssistantError("Offline")
        if call.data["entity_id"] == "light.delayed" and call.service == "turn_on":
            return
        state = hass.states.get(call.data["entity_id"])
        assert state
        attrs: dict[str, Any] = {
            "supported_color_modes": state.attributes.get("supported_color_modes")
        }
        attrs.update({k: v for k, v in call.data.items() if k != "entity_id"})
        if "brightness_pct" in attrs:
            attrs["brightness"] = round(255 * attrs.pop("brightness_pct") / 100)
        hass.states.async_set(
            call.data["entity_id"],
            "on" if call.service == "turn_on" else "off",
            attrs,
            context=call.context,
        )

    for domain in ("light", "switch"):
        for service in ("turn_on", "turn_off"):
            hass.services.async_register(domain, service, record)
    return calls


async def test_preview_and_execution_share_one_plan(
    hass: HomeAssistant, house: list[ServiceCall]
) -> None:
    fixture(hass, "reading", "role_key", "xy", supported_features=LightEntityFeature.TRANSITION)
    fixture(hass, "ceiling", "role_fill", "color_temp", min_color_temp_kelvin=2700)
    fixture(hass, "dimmer", "role_fill", "brightness")
    fixture(hass, "play", "role_accent", "rgbww")
    fixture(hass, "back", "role_back", "color_temp")
    fixture(hass, "plug", "role_spark", domain="switch")
    fixture(hass, "study", "role_key", area="study")
    data = {
        "floor_id": "ground",
        "area_id": ["den"],
        "transition": 2,
        "palette": {"key": [255, 1, 3, 70], "back_pct": 0, "spark": False},
    }
    plan = by_entity(await apply(hass, preview=True, **data))
    assert house == []
    assert "light.study" not in plan
    assert plan["light.reading"]["data"] == {
        "rgb_color": [255, 1, 3],
        "brightness_pct": 70,
        "transition": 2,
    }
    assert plan["light.ceiling"]["data"] == {"color_temp_kelvin": 2700, "brightness_pct": 40}
    assert plan["light.dimmer"]["data"] == {"brightness_pct": 40}
    assert plan["light.play"]["data"] == {"rgb_color": [255, 68, 42], "brightness_pct": 55}
    assert plan["light.back"]["service"] == "light.turn_off"
    assert plan["switch.plug"]["service"] == "switch.turn_off"
    context = Context()
    sent = by_entity(await apply(hass, context=context, **data))
    assert len(house) == len(plan) == 6
    for call in house:
        entity = call.data["entity_id"]
        assert call.context is context
        assert call.data == {"entity_id": entity, **plan[entity]["data"]}
        assert sent[entity] == {**plan[entity], "status": "sent"}


async def test_relays_choose_closest_power_and_zero_swatches_are_off(
    hass: HomeAssistant, house: list[ServiceCall]
) -> None:
    for role in ("key", "fill", "accent", "back", "spark"):
        fixture(hass, role, f"role_{role}", "onoff")
    fixture(hass, "dimmer", "role_key", "brightness")
    sleep = by_entity(await apply(hass, area_id="den", look="sleep", preview=True))
    for name in ("key", "fill", "accent", "back", "spark"):
        assert sleep[f"light.{name}"]["service"] == "light.turn_off"
    sent = by_entity(await apply(hass, area_id="den", palette={"key": [255, 0, 0, 0]}))
    for name in ("key", "fill", "back", "dimmer"):
        assert sent[f"light.{name}"]["service"] == "light.turn_off"
    for name in ("accent", "spark"):
        assert sent[f"light.{name}"]["service"] == "light.turn_on"
        assert sent[f"light.{name}"]["data"] == {}


async def test_exclusions_and_partial_failure(
    hass: HomeAssistant, house: list[ServiceCall]
) -> None:
    fixture(hass, "stairs", "role_path")
    fixture(hass, "strip", "hypercolor_owned")
    fixture(hass, "other", "unrelated")
    fixture(hass, "broken", "role_key")
    fixture(hass, "group", "role_key", platform="group")
    fixture(hass, "works", "role_key")
    fixture(hass, "fan", "role_fill", domain="switch")
    fixture(hass, "hub", "role_key", platform=DOMAIN)
    fixture(hass, "ambiguous", "role_fill")
    er.async_get(hass).async_update_entity("light.ambiguous", labels={"role_fill", "role_back"})
    fixture(hass, "missing", "role_key")
    hass.states.async_set("light.missing", "unavailable")
    result = await apply(hass, whole_house=True)
    assert result["error"] == "1 of 2 commands failed."
    targets = by_entity(result)
    assert targets["light.works"]["status"] == "sent"
    assert targets["light.broken"]["status"] == "failed"
    assert {t["reason"] for t in targets.values() if t["status"] == "skipped"} == {
        "path",
        "hypercolor_owned",
        "unlabelled",
        "group",
        "conflicting_roles",
        "unavailable",
        "hub_or_device",
    }
    assert len(house) == 2


async def test_no_scope_widening(hass: HomeAssistant, house: list[ServiceCall]) -> None:
    fixture(hass, "lamp", "role_key")
    for data in [
        {},
        {"area_id": ["den", "typo"]},
        {"floor_id": "typo"},
        {"whole_house": True, "area_id": "den"},
        {"area_id": "den", "zone_effects": {"light.lamp": "Borealis"}},
    ]:
        with pytest.raises(ServiceValidationError):
            await apply(hass, **data)
    for data in [{"area_id": []}, {"area_id": "den", "palette": {"accent": [1, 300, 2, 90]}}]:
        with pytest.raises(vol.Invalid):
            await apply(hass, **data)
    assert "error" in await apply(hass, area_id="study")
    assert "error" in await apply(hass, area_id="den", mode="live")
    assert not house


async def test_permissions_in_preview_and_execution(
    hass: HomeAssistant, house: list[ServiceCall], hass_read_only_user: MockUser
) -> None:
    fixture(hass, "lamp", "role_key")
    for preview in [True, False]:
        result = await apply(
            hass, area_id="den", preview=preview, context=Context(user_id=hass_read_only_user.id)
        )
        assert by_entity(result)["light.lamp"]["reason"] == "no_control"
    assert not house


async def test_zone_effects_use_real_zone_light(
    hass: HomeAssistant, enable_custom_integrations: None, fake_daemon: FakeHypercolorDaemon
) -> None:
    entry = await setup_entry(hass, port=fake_daemon.port)
    area = ar.async_get(hass).async_create("Den")
    zone = first_state(hass, "light", lambda state: bool(state.attributes.get("zone_id")))
    er.async_get(hass).async_update_entity(zone.entity_id, area_id=area.id)
    await hass.async_block_till_done()
    unavailable = await apply(hass, area_id=area.id)
    assert by_entity(unavailable)[zone.entity_id]["reason"] == "effect_unavailable"
    assert not fake_daemon.applied_effects
    result = await apply(
        hass, area_id=area.id, mode="live", zone_effects={zone.entity_id: "Rainbow"}
    )
    assert by_entity(result)[zone.entity_id]["status"] == "sent"
    assert fake_daemon.applied_effects[-1]["effect_id"] == "rainbow"
    assert fake_daemon.applied_effects[-1]["zone"] == zone.attributes["zone_id"]
    assert fake_daemon.applied_effects[-1]["brightness"] == pytest.approx(0.55, abs=0.003)
    try:
        result = await apply(hass, area_id=area.id, mode="static")
        assert by_entity(result)[zone.entity_id]["status"] == "sent"
        assert fake_daemon.applied_effects[-1]["controls"]["color"]["kind"] == "color_linear"
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_restore_preserves_manual_change_and_is_scoped_to_caller(
    hass: HomeAssistant, house: list[ServiceCall], hass_read_only_user: MockUser
) -> None:
    fixture(hass, "reading", "role_key")
    fixture(hass, "fill", "role_fill")
    result = await apply(hass, area_id="den", remember_as="evening")
    assert result["remembered"] == ["light.fill", "light.reading"]
    with pytest.raises(ServiceValidationError, match="before using"):
        await apply(hass, area_id="den", remember_as="evening")
    hass.states.async_set("light.reading", "on", {"brightness": 100})
    with pytest.raises(ServiceValidationError, match="No completed look"):
        await hass.services.async_call(
            DOMAIN,
            "restore_look",
            {"name": "evening"},
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )
    result = await hass.services.async_call(
        DOMAIN, "restore_look", {"name": "evening"}, blocking=True, return_response=True
    )
    assert result is not None
    assert by_entity(result)["light.reading"]["reason"] == "changed"
    assert by_entity(result)["light.fill"]["status"] == "sent"
    assert hass.states.is_state("light.fill", "off")
    assert hass.states.is_state("light.reading", "on")
    assert len(house) == 3


@pytest.fixture
def scripts() -> dict[str, Any]:
    return yaml.safe_load((Path(__file__).parents[1] / "examples" / "assist.yaml").read_text())


async def test_assist_script_returns_the_real_action_report(
    hass: HomeAssistant, house: list[ServiceCall], scripts: dict[str, Any]
) -> None:
    fixture(hass, "lamp", "role_key")
    assert await async_setup_component(hass, "script", {"script": scripts})
    context = llm.LLMContext(
        platform="test", context=Context(), language="en", assistant="conversation", device_id=None
    )
    tool = llm.ActionTool(hass, "script", "hypercolor_look")
    preview = llm.ToolInput(
        tool_name=tool.name, tool_args={"look": "ember", "rooms": ["Den"], "preview": True}
    )
    result = await tool.async_call(hass, preview, context)
    assert isinstance(result["result"], dict)
    assert by_entity(result["result"])["light.lamp"]["status"] == "planned"
    assert not house
    missing = llm.ToolInput(tool_name=tool.name, tool_args={"look": "ember", "rooms": ["Nowhere"]})
    with pytest.raises((vol.Invalid, HomeAssistantError)):
        await tool.async_call(hass, missing, context)
    assert not house
    execute = llm.ToolInput(
        tool_name=tool.name,
        tool_args={
            "look": "ember",
            "floor_names": ["Ground"],
            "remember_as": "dinner",
            "restore_after": 30,
        },
    )
    result = await tool.async_call(hass, execute, context)
    assert isinstance(result["result"], dict)
    assert result["result"]["remembered"] == ["light.lamp"]
    assert result["result"]["restore_after"] == 30
    undo = llm.ActionTool(hass, "script", "hypercolor_restore")
    restore = llm.ToolInput(tool_name=undo.name, tool_args={"name": "dinner"})
    result = await undo.async_call(hass, restore, context)
    assert isinstance(result["result"], dict)
    assert by_entity(result["result"])["light.lamp"]["status"] == "sent"
    assert hass.states.is_state("light.lamp", "off")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=33))
    await hass.async_block_till_done()
    assert len(house) == 2


async def test_timer_restores_unchanged_lights(
    hass: HomeAssistant, house: list[ServiceCall]
) -> None:
    fixture(hass, "lamp", "role_fill")
    with pytest.raises(ServiceValidationError, match="remember_as"):
        await apply(hass, area_id="den", restore_after=5)
    result = await apply(hass, area_id="den", remember_as="dinner", restore_after=5)
    assert result["restore_after"] == 5
    assert hass.states.is_state("light.lamp", "on")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await hass.async_block_till_done()
    assert hass.states.is_state("light.lamp", "off")
    assert len(house) == 2


async def test_zone_entity_ids_disambiguate_daemons_with_matching_zone_ids(
    hass: HomeAssistant, house: list[ServiceCall]
) -> None:
    entities = er.async_get(hass)
    for name in ("first", "second", "paused"):
        entry = MockConfigEntry(domain=DOMAIN, title=name, unique_id=name)
        entry.runtime_data = SimpleNamespace(
            snapshot=SimpleNamespace(state=SimpleNamespace(paused=name == "paused"))
        )
        entry.add_to_hass(hass)
        entry.mock_state(hass, ConfigEntryState.LOADED)
        entity = entities.async_get_or_create(
            "light", DOMAIN, f"{name}:zone:primary", config_entry=entry, suggested_object_id=name
        )
        entities.async_update_entity(entity.entity_id, area_id="den")
        hass.states.async_set(
            entity.entity_id,
            "on",
            {"zone_id": "primary", "effect_list": ["Borealis", "Ember Glow"], "layer_count": 1},
        )
    result = await apply(hass, area_id="den", zone_effects={"light.second": "Borealis"})
    assert by_entity(result)["light.paused"]["reason"] == "daemon_paused"
    assert {call.data["entity_id"]: call.data["effect"] for call in house} == {
        "light.first": "Ember Glow",
        "light.second": "Borealis",
    }


async def test_rgb_only_back_light_gets_white_and_skips_restore_after_new_exclusion(
    hass: HomeAssistant, house: list[ServiceCall]
) -> None:
    fixture(hass, "back", "role_back")
    result = await apply(hass, area_id="den", remember_as="dinner")
    assert result["remembered"] == ["light.back"]
    r, g, b = house[0].data["rgb_color"]
    assert r > g > b
    er.async_get(hass).async_update_entity("light.back", labels={"role_back", "role_path"})
    response = await hass.services.async_call(
        DOMAIN, "restore_look", {"name": "dinner"}, blocking=True, return_response=True
    )
    assert response is not None
    assert by_entity(response)["light.back"]["reason"] == "no_longer_eligible"
    assert len(house) == 1


async def undo(hass: HomeAssistant, name: str = "dinner") -> dict[str, Any]:
    report = await hass.services.async_call(
        DOMAIN, "restore_look", {"name": name}, blocking=True, return_response=True
    )
    assert report
    return report


async def test_delayed_report_and_nested_look_restore(
    hass: HomeAssistant, house: list[ServiceCall]
) -> None:
    lamp = fixture(hass, "delayed", "role_key", "xy")
    reading = fixture(hass, "reading", "role_fill")
    result = await apply(hass, area_id="den", remember_as="dinner", transition=4)
    assert result["remembered"] == [lamp, reading]
    assert hass.states.is_state(lamp, "off")
    x, y = color_RGB_to_xy(255, 171, 83)
    hass.states.async_set(lamp, "on", {"xy_color": [x + 0.001, y], "brightness": 141})
    er.async_get(hass).async_update_entity(lamp, area_id="study")
    await apply(hass, look="sleep", area_id="den", remember_as="movie")
    assert by_entity(await undo(hass, "movie"))[reading]["status"] == "sent"
    er.async_get(hass).async_update_entity(lamp, area_id="den")
    result = await undo(hass)
    assert all(t["status"] == "sent" for t in result["targets"])
    assert all(hass.states.is_state(light, "off") for light in [lamp, reading])


async def test_retry_only_failed_and_unavailable_targets(
    hass: HomeAssistant, house: list[ServiceCall]
) -> None:
    failed = fixture(hass, "failed", "role_fill")
    missing = fixture(hass, "missing", "role_key")
    restored = fixture(hass, "restored", "role_key")
    await apply(hass, area_id="den", remember_as="dinner")
    hass.states.async_set(missing, "unavailable")

    async def fail_once(call: ServiceCall) -> None:
        if call.data["entity_id"] == failed:
            raise HomeAssistantError("Offline")
        hass.states.async_set(call.data["entity_id"], "off")

    hass.services.async_register("light", "turn_off", fail_once)
    first = await undo(hass)
    assert first["remaining"] == [failed, missing]
    assert by_entity(first)[failed]["status"] == "failed"
    assert by_entity(first)[restored]["status"] == "sent"
    hass.states.async_set(failed, "on", {"brightness": 23, "rgb_color": [255, 110, 54]})
    hass.states.async_set(missing, "on", {"brightness": 140, "rgb_color": [255, 171, 83]})
    second = await undo(hass)
    assert set(by_entity(second)) == {failed, missing}
    assert by_entity(second)[failed]["reason"] == "changed"
    assert by_entity(second)[missing]["status"] == "sent"
    assert "remaining" not in second
    with pytest.raises(ServiceValidationError):
        await undo(hass)


@pytest.fixture
def scenes(hass: HomeAssistant, house: list[ServiceCall]) -> AsyncMock:
    client = AsyncMock()

    async def compose(request: ComposeSceneRequest) -> ComposedScene:
        if not request.preview:
            assert (request.run_epoch, request.revision) == ("epoch", 11)
        client.get_scene.return_value = SimpleNamespace(
            id="temp",
            name=request.name,
            mutation_mode="snapshot",
            zones=[
                SimpleNamespace(
                    id=z.zone,
                    enabled=bool(z.enabled),
                    brightness=z.brightness / 100 if isinstance(z.brightness, int) else 0.502,
                )
                for z in request.zones
            ],
        )
        return ComposedScene(
            name=request.name,
            preview=bool(request.preview),
            revision=11 if request.preview else 12,
            run_epoch="epoch",
            scene_id=None if request.preview else "temp",
            zones=[
                ComposedZone(
                    id=zone.zone,
                    name=zone.zone,
                    enabled=bool(zone.enabled),
                    brightness=zone.brightness if isinstance(zone.brightness, int) else 50,
                    member_count=1,
                )
                for zone in request.zones
            ],
        )

    client.compose_scene.side_effect = compose
    client.get_live_scene.return_value = SimpleNamespace(
        run_epoch="epoch",
        revision=15,
        zones=[
            SimpleNamespace(
                id=name, scene=SimpleNamespace(id="temp"), enabled=True, brightness=0.55
            )
            for name in ("den", "hall")
        ],
    )
    entry = MockConfigEntry(domain=DOMAIN, title="Test", unique_id="hub")
    entry.runtime_data = SimpleNamespace(
        snapshot=SimpleNamespace(
            state=SimpleNamespace(paused=False),
            catalog=SimpleNamespace(
                effects=SimpleNamespace(resolve=Mock(return_value="ember-id"))
            ),
        ),
        server=SimpleNamespace(instance_id="hub"),
        client=client,
        async_mutate=lambda op: op(),
    )
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    entities = er.async_get(hass)
    for name in ("den", "hall"):
        entity = entities.async_get_or_create(
            "light", DOMAIN, f"hub:zone:{name}", config_entry=entry, suggested_object_id=name
        )
        entities.async_update_entity(entity.entity_id, area_id="den")
        hass.states.async_set(
            entity.entity_id,
            "off" if name == "hall" else "on",
            {
                "zone_id": name,
                "effect_list": ["Ember Glow"],
                "layer_count": 3,
                "supported_color_modes": ["rgb"],
            },
        )
    return client


async def test_temporary_zones_use_one_fenced_scene(
    hass: HomeAssistant, scenes: AsyncMock, house: list[ServiceCall]
) -> None:
    args = {"area_id": "den", "mode": "static", "remember_as": "dinner"}
    preview = await apply(hass, preview=True, **args)
    assert all(t["status"] == "planned" for t in preview["targets"])
    assert scenes.compose_scene.await_args.args[0].preview
    scenes.activate_scene.assert_not_awaited()
    result = await apply(hass, **args)
    assert result["remembered"] == ["light.den", "light.hall"]
    assert all(t["scene_id"] == "temp" for t in result["targets"])
    assert scenes.compose_scene.await_count == 3
    recipe = scenes.compose_scene.await_args.args[0]
    assert all(zone.color == "#ffab53" and zone.enabled for zone in recipe.zones)
    scenes.activate_scene.assert_awaited_once_with(
        "temp", zones=["den", "hall"], if_match="epoch:12"
    )
    scenes.get_live_scene.return_value.zones[1].scene.id = "newer"
    restored = by_entity(await undo(hass))
    scenes.delete_scene.assert_awaited_once_with("temp", if_match='"epoch:15"')
    assert restored["light.hall"]["reason"] == "changed"
    assert restored["light.den"]["status"] == "sent"
    scenes.deactivate_scene.assert_not_awaited()
    assert not house


async def test_zone_retry_rechecks_dials_and_preserves_manual_dim(
    hass: HomeAssistant, scenes: AsyncMock
) -> None:
    await apply(hass, area_id="den", remember_as="dinner")
    assert all(zone.effect == "ember-id" for zone in scenes.compose_scene.await_args.args[0].zones)
    scenes.delete_scene.side_effect = HomeAssistantError("stale revision")
    first = await undo(hass)
    assert first["remaining"] == ["light.den", "light.hall"]
    live = scenes.get_live_scene.return_value
    live.revision += 1
    live.zones[0].brightness = 0.28
    restored = by_entity(await undo(hass))
    assert restored["light.den"]["scene_retained"]
    assert restored["light.den"]["reason"] == "changed"
    assert restored["light.hall"]["status"] == "sent"
    scenes.deactivate_scene.assert_awaited_once_with(
        scene="temp", zones=["hall"], if_match='"epoch:16"'
    )
    assert scenes.delete_scene.await_count == 1


async def test_renamed_scene_is_never_deleted(hass: HomeAssistant, scenes: AsyncMock) -> None:
    await apply(hass, area_id="den", remember_as="dinner")
    scenes.get_scene.return_value.name = "My movie scene"
    restored = await undo(hass)
    assert all(t["scene_retained"] for t in restored["targets"])
    scenes.delete_scene.assert_not_awaited()
    scenes.deactivate_scene.assert_not_awaited()


@pytest.mark.parametrize("enabled", [True, False])
async def test_power_only_look_respects_fractional_brightness(
    hass: HomeAssistant, scenes: AsyncMock, enabled: bool
) -> None:
    registry = er.async_get(hass)
    for name in ("den", "hall"):
        registry.async_update_entity(f"light.{name}", labels={"role_spark"})
    await apply(
        hass, area_id="den", mode="static", palette={"spark": enabled}, remember_as="dinner"
    )
    den, hall = scenes.get_live_scene.return_value.zones
    den.enabled = hall.enabled = enabled
    den.brightness = 0.502
    hall.brightness = 0.503
    result = by_entity(await undo(hass))
    assert result["light.den"]["status"] == "sent"
    assert result["light.hall"]["scene_retained"]
    scenes.deactivate_scene.assert_awaited_once_with(
        scene="temp", zones=["den"], if_match='"epoch:15"'
    )
