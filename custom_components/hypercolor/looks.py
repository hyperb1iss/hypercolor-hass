"""Plan one lighting look across Home Assistant fixtures and Hypercolor zones."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from dataclasses import dataclass, field
from typing import Any

import voluptuous as vol
from homeassistant.auth.models import User
from homeassistant.auth.permissions.const import POLICY_CONTROL, POLICY_READ
from homeassistant.components.light import (
    LightEntityFeature,
    brightness_supported,
    color_supported,
    color_temp_supported,
)
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import CALLBACK_TYPE, ServiceCall, State
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.helpers import (
    area_registry as ar,
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
    floor_registry as fr,
)
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.state import async_reproduce_state
from homeassistant.util.color import color_hs_to_xy, color_RGB_to_xy, color_temperature_to_rgb
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN
from .look_scenes import TemporaryScene
from .runtime_data import loaded_entry

type Record = dict[str, Any]

# Each swatch carries RGB and brightness percent. Keep the white point independent
# of RGB so a tunable lamp can use its white emitters.
LOOKS: dict[str, Record] = {
    "ember": {
        "key": [255, 171, 83, 55],
        "fill": [255, 110, 54, 22],
        "accent": [255, 68, 42, 55],
        "kelvin": 2200,
        "white_pct": 40,
        "back_pct": 20,
        "spark": True,
        "effect": "Ember Glow",
    },
    "aurora": {
        "key": [128, 255, 234, 60],
        "fill": [80, 250, 123, 24],
        "accent": [42, 123, 255, 60],
        "kelvin": 4000,
        "white_pct": 45,
        "back_pct": 30,
        "spark": True,
        "effect": "Borealis",
    },
    "nova": {
        "key": [255, 64, 255, 80],
        "fill": [225, 53, 255, 32],
        "accent": [128, 255, 234, 80],
        "kelvin": 2700,
        "white_pct": 35,
        "back_pct": 20,
        "spark": True,
        "effect": "Nebula Drift",
    },
    "work": {
        "key": [255, 241, 220, 100],
        "fill": [255, 255, 255, 55],
        "accent": [128, 255, 234, 70],
        "kelvin": 4300,
        "white_pct": 100,
        "back_pct": 85,
        "spark": False,
        "effect": "Hyperfocus",
    },
    "chill": {
        "key": [225, 53, 255, 40],
        "fill": [90, 20, 102, 16],
        "accent": [255, 106, 193, 40],
        "kelvin": 2200,
        "white_pct": 25,
        "back_pct": 25,
        "spark": True,
        "effect": "Lava Lamp",
    },
    "movie_night": {
        "key": [255, 99, 99, 10],
        "fill": [58, 10, 92, 4],
        "accent": [128, 255, 234, 10],
        "kelvin": 2200,
        "white_pct": 5,
        "back_pct": 0,
        "spark": False,
        "effect": "Ambilight",
    },
    "sleep": {
        "key": [65, 10, 5, 5],
        "fill": [56, 10, 4, 2],
        "accent": [110, 12, 6, 5],
        "kelvin": 2000,
        "white_pct": 3,
        "back_pct": 0,
        "spark": False,
        "effect": "Breathing",
    },
}

_PCT = vol.All(int, vol.Range(min=0, max=100))
_BYTE = vol.All(int, vol.Range(min=0, max=255))
_SWATCH = vol.ExactSequence([_BYTE, _BYTE, _BYTE, _PCT])
_ROLES = {"role_key", "role_fill", "role_accent", "role_back", "role_spark"}
_IDS = vol.All(cv.ensure_list, [cv.string], vol.Length(min=1))


@dataclass(slots=True)
class _Saved:
    before: State
    command: Record
    registry_id: str
    scene: TemporaryScene | None = None


type Job = tuple[list[Record], Awaitable[None]]


@dataclass(slots=True)
class _Snapshot:
    states: dict[str, _Saved] = field(default_factory=dict)
    cancel: CALLBACK_TYPE | None = None


_SAVED = HassKey[dict[tuple[str | None, str], _Snapshot | None]]("hypercolor.saved_looks")
_NAME = vol.All(str, str.strip, vol.Length(min=1, max=80))
RESTORE_LOOK_SCHEMA = vol.Schema({vol.Required("name"): _NAME})


APPLY_LOOK_SCHEMA = vol.Schema(
    {
        vol.Required("look"): vol.In(LOOKS),
        vol.Optional("remember_as"): _NAME,
        vol.Optional("restore_after"): vol.All(vol.Coerce(float), vol.Range(min=1, max=86400)),
        vol.Optional("mode", default="mixed"): vol.In(["mixed", "static", "live"]),
        vol.Optional("area_id"): _IDS,
        vol.Optional("floor_id"): _IDS,
        vol.Optional("whole_house", default=False): bool,
        vol.Optional("preview", default=False): bool,
        vol.Optional("transition", default=0): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=300)
        ),
        vol.Optional("zone_effects"): {cv.entity_id: vol.All(cv.string, vol.Length(min=1))},
        vol.Optional("palette"): {
            vol.Optional("key"): _SWATCH,
            vol.Optional("fill"): _SWATCH,
            vol.Optional("accent"): _SWATCH,
            vol.Optional("kelvin"): vol.All(int, vol.Range(min=1000, max=40000)),
            vol.Optional("white_pct"): _PCT,
            vol.Optional("back_pct"): _PCT,
            vol.Optional("spark"): bool,
            vol.Optional("effect"): vol.All(cv.string, vol.Length(min=1)),
        },
    }
)


def _areas(call: ServiceCall) -> set[str]:
    """Resolve only explicit scopes. A dropped voice argument must never mean every floor."""
    areas = set(call.data.get("area_id", []))
    floors = set(call.data.get("floor_id", []))
    registry = ar.async_get(call.hass)
    if call.data["whole_house"]:
        if areas or floors:
            raise ServiceValidationError("Choose specific areas and floors or the whole house.")
        return {area.id for area in registry.async_list_areas()}
    if not areas and not floors:
        raise ServiceValidationError("Choose an area, a floor, or whole_house.")
    for area_id in areas:
        if not registry.async_get_area(area_id):
            raise ServiceValidationError(f"Unknown area: {area_id}")
    for floor_id in floors:
        if not fr.async_get(call.hass).async_get_floor(floor_id):
            raise ServiceValidationError(f"Unknown floor: {floor_id}")
    return areas | {area.id for area in registry.async_list_areas() if area.floor_id in floors}


def _fixture_data(state: State, role: str, palette: Record) -> Record:
    if role == "spark":
        return {} if palette["spark"] else {"brightness_pct": 0}
    modes = state.attributes.get("supported_color_modes")
    level = palette["back_pct"] if role == "back" else palette[role][3]
    if not level or not brightness_supported(modes):
        # A relay can only reach the two endpoints. Use the closer one.
        return {} if level >= 50 else {"brightness_pct": 0}

    if role != "back" and color_supported(modes):
        r, g, b, pct = palette[role]
        return {"rgb_color": [r, g, b], "brightness_pct": pct}
    pct = palette["back_pct"] if role == "back" else palette["white_pct"]
    if color_temp_supported(modes):
        low = state.attributes.get("min_color_temp_kelvin") or 1000
        high = state.attributes.get("max_color_temp_kelvin") or 40000
        return {"color_temp_kelvin": min(high, max(low, palette["kelvin"])), "brightness_pct": pct}
    if color_supported(modes):
        rgb = [round(c) for c in color_temperature_to_rgb(palette["kelvin"])]
        return {"rgb_color": rgb, "brightness_pct": pct}
    return {"brightness_pct": pct}


def _command(call: ServiceCall, state: State, role: str, palette: Record, zone: bool) -> Record:
    if (
        zone
        and call.data["mode"] == "static"
        and not color_supported(state.attributes.get("supported_color_modes"))
    ):
        return {"reason": "color_unavailable"}
    if zone and call.data["mode"] != "static":
        effect = call.data.get("zone_effects", {}).get(state.entity_id, palette["effect"])
        if effect not in (state.attributes.get("effect_list") or []):
            return {"reason": "effect_unavailable", "effect": effect}
        data = {"effect": effect, "brightness_pct": palette["key"][3]}
    else:
        data = _fixture_data(state, role, palette)
    service = "turn_on"
    if data.get("brightness_pct") == 0:
        service = "turn_off"
        data = {}
    if (
        state.domain == "light"
        and call.data["transition"]
        and state.attributes.get("supported_features", 0) & LightEntityFeature.TRANSITION
    ):
        data["transition"] = call.data["transition"]
    return {"service": f"{state.domain}.{service}", "data": data}


def _exclude(state: State, entity: er.RegistryEntry, labels: set[str]) -> str | None:
    zone = entity.platform == DOMAIN
    if "role_path" in labels:
        return "path"
    if not zone and "hypercolor_owned" in labels:
        return "hypercolor_owned"
    if entity.platform == "group" or "entity_id" in state.attributes:
        return "group"
    if zone and not state.attributes.get("zone_id"):
        return "hub_or_device"
    if state.state not in (STATE_ON, STATE_OFF):
        return "unavailable"
    return None


def _plan(
    call: ServiceCall, state: State, entity: er.RegistryEntry, labels: set[str], palette: Record
) -> Record:
    zone = entity.platform == DOMAIN
    roles = labels & _ROLES
    if reason := _exclude(state, entity, labels):
        return {"reason": reason}
    if not zone and call.data["mode"] == "live":
        return {"reason": "live_only"}
    if len(roles) > 1 or (not roles and not zone):
        return {"reason": "conflicting_roles" if roles else "unlabelled"}
    role = next(iter(roles), "role_key").removeprefix("role_")
    if zone and (
        not entity.config_entry_id
        or loaded_entry(call.hass, entity.config_entry_id).runtime_data.snapshot.state.paused
    ):
        return {"reason": "daemon_paused"}
    command = _command(call, state, role, palette, zone)
    if zone:
        command["zone_id"] = state.attributes["zone_id"]
    return {"role": role, **command}


async def _caller(call: ServiceCall) -> User | None:
    user = None
    if call.context.user_id:
        user = await call.hass.auth.async_get_user(call.context.user_id)
        if user is None:
            raise Unauthorized
    return user


def _location(call: ServiceCall, entity: er.RegistryEntry) -> tuple[str | None, set[str]]:
    device = dr.async_get(call.hass).async_get(entity.device_id) if entity.device_id else None
    # A hub can drive the entire house. Its area does not locate any of its zones.
    area = entity.area_id or (device.area_id if device and entity.platform != DOMAIN else None)
    labels = entity.labels | (device.labels if device else set())
    return area, labels


async def _targets(call: ServiceCall) -> list[Record]:
    areas = _areas(call)
    palette = LOOKS[call.data["look"]] | call.data.get("palette", {})
    user = await _caller(call)
    entities = er.async_get(call.hass)
    targets = []
    zones = set()
    for state in call.hass.states.async_all(["light", "switch"]):
        entity_id = state.entity_id
        entity = entities.async_get(entity_id)
        if not entity or entity.disabled:
            continue
        area, labels = _location(call, entity)
        if area not in areas or (
            user and not user.permissions.check_entity(entity_id, POLICY_READ)
        ):
            continue
        if state.domain == "switch" and "role_spark" not in entity.labels:
            continue
        if entity.platform == DOMAIN and state.attributes.get("zone_id"):
            zones.add(entity_id)
        action = _plan(call, state, entity, labels, palette)
        if user and not user.permissions.check_entity(entity_id, POLICY_CONTROL):
            action = {"reason": "no_control"}
        targets.append({"entity_id": entity_id, "area_id": area, **action})
    if (overrides := call.data.get("zone_effects")) and (
        call.data["mode"] == "static" or not overrides.keys() <= zones
    ):
        raise ServiceValidationError(
            "Use zone_effects only for selected Hypercolor zone lights in mixed or live mode."
        )
    return sorted(targets, key=lambda target: target["entity_id"])


def _capture(call: ServiceCall, target: Record) -> _Saved:
    entity_id = target["entity_id"]
    before = call.hass.states.get(entity_id)
    entity = er.async_get(call.hass).async_get(entity_id)
    if not entity or not before:
        raise ServiceValidationError(f"{entity_id} disappeared")
    return _Saved(before, target, entity.id)


async def _send(call: ServiceCall, target: Record, snapshot: _Snapshot | None) -> None:
    saved = _capture(call, target)
    domain, service = target["service"].split(".")
    await call.hass.services.async_call(
        domain,
        service,
        {"entity_id": target["entity_id"], **target["data"]},
        blocking=True,
        context=call.context,
    )
    # A bridge may not report the new state until after the service returns.
    if snapshot is not None:
        snapshot.states[target["entity_id"]] = saved


async def _compose(
    call: ServiceCall, entry_id: str, targets: list[Record], snapshot: _Snapshot
) -> None:
    runtime = loaded_entry(call.hass, entry_id).runtime_data
    saved = [_capture(call, target) for target in targets]
    scene = await TemporaryScene.compose(
        entry_id, runtime, targets, call.data["remember_as"], preview=call.data["preview"]
    )
    if scene is None:
        return
    # Even a lost activation response must leave the scene reachable for undo.
    for item in saved:
        item.scene = scene
        snapshot.states[item.before.entity_id] = item
    await scene.activate(runtime)


def _apply_jobs(call: ServiceCall, planned: list[Record], snapshot: _Snapshot | None) -> list[Job]:
    jobs: list[Job] = []
    zones: dict[str, list[Record]] = {}
    for target in planned:
        if snapshot and "zone_id" in target:
            entity = er.async_get(call.hass).async_get(target["entity_id"])
            if not entity or not entity.config_entry_id:
                raise ServiceValidationError("Zone disappeared.")
            zones.setdefault(entity.config_entry_id, []).append(target)
        elif not call.data["preview"]:
            jobs.append(([target], _send(call, target, snapshot)))
    if snapshot:
        jobs.extend(
            (group, _compose(call, entry, group, snapshot)) for entry, group in zones.items()
        )
    return jobs


def _schedule(call: ServiceCall, name: str, snapshot: _Snapshot, delay: float) -> CALLBACK_TYPE:
    hass = call.hass
    context = call.context

    async def restore(*_: object) -> None:
        if hass.data[_SAVED].get((context.user_id, name)) is snapshot:
            await hass.services.async_call(
                DOMAIN, "restore_look", {"name": name}, context=context, blocking=True
            )

    return async_call_later(hass, delay, restore)


async def async_apply_look(call: ServiceCall) -> Record:
    name = call.data.get("remember_as", "")
    delay = call.data.get("restore_after")
    if delay and not name:
        raise ServiceValidationError("Set remember_as when choosing a restore time.")
    targets = await _targets(call)
    preview = call.data["preview"]
    planned = [target for target in targets if "service" in target]
    response = {
        "look": call.data["look"],
        "mode": call.data["mode"],
        "preview": preview,
        "targets": targets,
    }
    for target in targets:
        target["status"] = "planned" if "service" in target else "skipped"
    if not planned:
        response["error"] = "No eligible fixtures or zones matched."
        return _report(call, response)
    snapshots = call.hass.data.setdefault(_SAVED, {})
    key = (call.context.user_id, name)
    if name and key in snapshots:
        raise ServiceValidationError(f"Restore {name!r} before using its name again.")
    snapshot = _Snapshot() if name else None
    if snapshot and not preview:
        snapshots[key] = None
    try:
        await _dispatch(response, _apply_jobs(call, planned, snapshot))
    finally:
        if snapshot and not preview:
            response["remembered"] = sorted(snapshot.states)
            if not snapshot.states:
                del snapshots[key]
            else:
                snapshots[key] = snapshot
                if delay:
                    snapshot.cancel = _schedule(call, name, snapshot, delay)
                    response["restore_after"] = delay
    return _report(call, response)


async def _dispatch(response: Record, jobs: list[Job]) -> None:
    results = await asyncio.gather(*(job for _, job in jobs), return_exceptions=True)
    failures = 0
    total = 0
    for (targets, _), result in zip(jobs, results, strict=True):
        for target in targets:
            total += 1
            if isinstance(result, BaseException):
                failures += 1
                target.update(status="failed", reason=type(result).__name__)
            elif target["status"] != "skipped" and not response.get("preview"):
                target["status"] = "sent"
    if failures:
        response["error"] = f"{failures} of {total} commands failed."


def _report(call: ServiceCall, response: Record) -> Record:
    if "error" in response and not call.return_response:
        raise ServiceValidationError(response["error"])
    return response


def _same_color(current: State, data: Record) -> bool:
    attrs = current.attributes
    if "color_temp_kelvin" in data:
        # Devices using mireds round white points during conversion.
        kelvin = attrs.get("color_temp_kelvin")
        return bool(kelvin and abs(1e6 / kelvin - 1e6 / data["color_temp_kelvin"]) <= 1)
    if "rgb_color" not in data:
        return True
    xy = attrs.get("xy_color")
    if not xy and (rgb := attrs.get("rgb_color")):
        xy = color_RGB_to_xy(*rgb)
    if not xy and (hs := attrs.get("hs_color")):
        xy = color_hs_to_xy(*hs)
    wanted = color_RGB_to_xy(*data["rgb_color"])
    return bool(xy and all(abs(a - b) <= 0.005 for a, b in zip(xy, wanted, strict=True)))


def _matches(current: State, command: Record) -> bool:
    if command["service"].endswith(".turn_off"):
        return current.state == STATE_OFF
    if current.state != STATE_ON:
        return False
    data = command["data"]
    if "brightness_pct" in data:
        level = current.attributes.get("brightness")
        if level is None or abs(level - round(255 * data["brightness_pct"] / 100)) > 1:
            return False
    return _same_color(current, data)


def _eligible(call: ServiceCall, user: User | None, item: _Saved) -> str | None:
    entity_id = item.before.entity_id
    entity = er.async_get(call.hass).async_get(entity_id)
    current = call.hass.states.get(entity_id)
    if not entity or entity.disabled or entity.id != item.registry_id:
        return "no_longer_eligible"
    area, labels = _location(call, entity)
    if (
        area != item.command["area_id"]
        or (item.before.domain == "switch" and "role_spark" not in entity.labels)
        or (user and not user.permissions.check_entity(entity_id, POLICY_CONTROL))
    ):
        return "no_longer_eligible"
    if not current or current.state not in (STATE_ON, STATE_OFF):
        return "unavailable"
    if _exclude(current, entity, labels) or (
        item.scene
        and (
            item.scene.entry_id != entity.config_entry_id
            or current.attributes.get("zone_id") != item.command["zone_id"]
        )
    ):
        return "no_longer_eligible"
    if not item.scene and not _matches(current, item.command):
        return "changed"
    return None


async def _restore_zones(call: ServiceCall, scene: TemporaryScene, targets: list[Record]) -> None:
    runtime = loaded_entry(call.hass, scene.entry_id).runtime_data
    await scene.restore(runtime, targets)


def _restore_jobs(
    call: ServiceCall, user: User | None, snapshot: _Snapshot, targets: list[Record]
) -> list[Job]:
    jobs: list[Job] = []
    zones: dict[str, tuple[TemporaryScene, list[Record]]] = {}
    for entity_id, item in snapshot.states.items():
        if user and not user.permissions.check_entity(entity_id, POLICY_READ):
            continue
        target: Record = {"entity_id": entity_id, "status": "planned"}
        targets.append(target)
        if reason := _eligible(call, user, item):
            target.update(status="skipped", reason=reason)
        elif item.scene:
            target["zone_id"] = item.command["zone_id"]
            _, group = zones.setdefault(item.scene.entry_id, (item.scene, []))
            group.append(target)
        else:
            jobs.append(
                ([target], async_reproduce_state(call.hass, item.before, context=call.context))
            )
    for scene, group in zones.values():
        jobs.append((group, _restore_zones(call, scene, group)))
    return jobs


async def async_restore_look(call: ServiceCall) -> Record:
    """Restore only lights still showing this caller's look. Keep failures retryable."""
    user = await _caller(call)
    key = (call.context.user_id, call.data["name"])
    snapshots = call.hass.data.get(_SAVED, {})
    if not (snapshot := snapshots.get(key)):
        raise ServiceValidationError("No completed look with that name for this caller.")
    snapshots[key] = None
    if snapshot.cancel:
        snapshot.cancel()
        snapshot.cancel = None
    targets: list[Record] = []
    response: Record = {"targets": targets}
    try:
        await _dispatch(response, _restore_jobs(call, user, snapshot, targets))
        snapshot.states = {
            target["entity_id"]: snapshot.states[target["entity_id"]]
            for target in targets
            if target["status"] == "failed" or target.get("reason") == "unavailable"
        }
        if snapshot.states:
            response["remaining"] = sorted(snapshot.states)
            response.setdefault("error", "Some lights are unavailable. Retry restore later.")
    finally:
        if snapshot.states:
            snapshots[key] = snapshot
        else:
            del snapshots[key]
    return _report(call, response)
