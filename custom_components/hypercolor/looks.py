"""Plan one lighting look across Home Assistant fixtures and Hypercolor zones."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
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
from homeassistant.util.color import color_temperature_to_rgb
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN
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

type SavedStates = dict[str, tuple[State, State, str]]


@dataclass(slots=True)
class _Snapshot:
    states: SavedStates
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
    if zone and call.data.get("remember_as") and state.attributes.get("layer_count") != 1:
        return {"reason": "cannot_restore_layers"}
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
    return {"role": role, **_command(call, state, role, palette, zone)}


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


async def _send(call: ServiceCall, target: Record, saved: SavedStates | None) -> None:
    entity_id = target["entity_id"]
    before = call.hass.states.get(entity_id)
    if before is None:
        raise ServiceValidationError(f"{entity_id} disappeared")
    domain, service = target["service"].split(".")
    await call.hass.services.async_call(
        domain,
        service,
        {"entity_id": target["entity_id"], **target["data"]},
        blocking=True,
        context=call.context,
    )
    after = call.hass.states.get(entity_id)
    if (
        saved is not None
        and after is not None
        and after.last_updated != before.last_updated
        and after.context.id == call.context.id
    ):
        saved[entity_id] = before, after, target["area_id"]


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
    if preview:
        return response
    saved = None
    if name:
        saved = {}
        snapshots[key] = None
    try:
        results = await asyncio.gather(
            *(_send(call, target, saved) for target in planned), return_exceptions=True
        )
    finally:
        if saved:
            snapshot = snapshots[key] = _Snapshot(saved)
            response["remembered"] = sorted(saved)
            if delay:
                snapshot.cancel = _schedule(call, name, snapshot, delay)
                response["restore_after"] = delay
        elif name:
            response["remembered"] = []
            del snapshots[key]
    return _outcomes(call, response, planned, results)


def _outcomes(
    call: ServiceCall, response: Record, planned: list[Record], results: list[BaseException | None]
) -> Record:
    failures = 0
    for target, result in zip(planned, results, strict=True):
        if isinstance(result, BaseException):
            failures += 1
            target.update(status="failed", reason=type(result).__name__)
        else:
            target["status"] = "sent"
    if failures:
        response["error"] = f"{failures} of {len(planned)} commands failed."
    return _report(call, response)


def _report(call: ServiceCall, response: Record) -> Record:
    if "error" in response and not call.return_response:
        raise ServiceValidationError(response["error"])
    return response


async def async_restore_look(call: ServiceCall) -> Record:
    """Restore only states still showing the temporary look, once per caller."""
    user = await _caller(call)
    key = (call.context.user_id, call.data["name"])
    snapshots = call.hass.data.get(_SAVED, {})
    if not (saved := snapshots.get(key)):
        raise ServiceValidationError("No completed look with that name for this caller.")
    del snapshots[key]
    if saved.cancel:
        saved.cancel()
    targets: list[Record] = []
    pending = []
    for entity_id, (before, after, area_id) in saved.states.items():
        if user and not user.permissions.check_entity(entity_id, POLICY_READ):
            continue
        entity = er.async_get(call.hass).async_get(entity_id)
        current = call.hass.states.get(entity_id)
        target: Record = {"entity_id": entity_id, "status": "skipped"}
        targets.append(target)
        if not entity or not current or current.last_updated != after.last_updated:
            target["reason"] = "changed"
            continue
        area, labels = _location(call, entity)
        if (
            area != area_id
            or _exclude(current, entity, labels)
            or (current.domain == "switch" and "role_spark" not in entity.labels)
            or (user and not user.permissions.check_entity(entity_id, POLICY_CONTROL))
        ):
            target["reason"] = "no_longer_eligible"
            continue
        pending.append((target, before))
    results = await asyncio.gather(
        *(async_reproduce_state(call.hass, before, context=call.context) for _, before in pending),
        return_exceptions=True,
    )
    return _outcomes(call, {"targets": targets}, [target for target, _ in pending], results)
