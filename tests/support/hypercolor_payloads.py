from __future__ import annotations

from typing import Any

from hypercolor.models import (
    ActivateSceneResponse,
    DeviceOrigin,
    DeviceSummary,
    DiagnoseResponse,
    DriverPresentation,
    EffectDetailResponse,
    EffectPresetSummary,
    EffectSummary,
    LayoutSummary,
    SceneDocument,
    SceneSummary,
    SegmentSummary,
    ServerInfo,
    SpatialLayout,
    SystemStatus,
    ZoneMember,
    ZoneResource,
)

from .wire import JsonObject, minimal

PRIMARY_ZONE_ID = "zone-primary"
PRIMARY_LAYER_ID = "5d1a0a2e-3d7c-4a8c-9a3d-0f1e2b3c4d5e"
PREVIEW_SCENE_ID = "0f6c1d2e-7a8b-4c9d-8e0f-1a2b3c4d5e6f"
COVER_VERSION = "3f8c692545879f0c2d0b5b68a4422ca05e091264140cae46884db588b6efe693"
COVER_PATH = "/api/v1/effects/{effect_id}/cover?v=" + COVER_VERSION
# What Home Assistant serves the same art as: its own path, short version.
HA_COVER_PATH = "/api/hypercolor/cover/{effect_id}?v=" + COVER_VERSION[:16]
COVER_BYTES = b"RIFF\x1a\x00\x00\x00WEBPVP8 test cover"

# What a daemon lists Solid Color as. "solid_color" is only a name that its
# routes accept in place of the id; no catalog or scene ever reports it.
SOLID_COLOR_ID = "4a4da9e5-5c02-4434-afa7-09adc7034bb7"
WHITE = {"kind": "color_linear", "value": {"r": 1.0, "g": 1.0, "b": 1.0, "a": 1.0}}

# The daemon ships some effects, Solid Color among them, with no cover art.
EFFECTS_WITHOUT_ART = frozenset({SOLID_COLOR_ID})

_EFFECT_NAMES = {"rainbow": "Rainbow", SOLID_COLOR_ID: "Solid Color"}


def effects() -> list[JsonObject]:
    return [
        minimal(
            EffectSummary,
            id="rainbow",
            name="Rainbow",
            description="Test rainbow",
            author="Hypercolor",
            category="ambient",
            source="html",
            runnable=True,
            version="1.0.0",
            audio_reactive=False,
            tags=["test"],
            cover_image_url=COVER_PATH.format(effect_id="rainbow"),
        ),
        minimal(
            EffectSummary,
            id=SOLID_COLOR_ID,
            name="Solid Color",
            description="Test solid color",
            author="Hypercolor",
            category="utility",
            source="html",
            runnable=True,
            version="1.0.0",
            audio_reactive=False,
            tags=["test"],
        ),
    ]


def effect_detail(effect_id: str) -> JsonObject:
    controls = [
        wire_control("speed", "Speed", 50.0),
        wire_control("brightness", "Brightness", 80.0),
    ]
    if effect_id == SOLID_COLOR_ID:
        controls += [
            {
                "id": "pattern",
                "name": "Pattern",
                "control_type": "dropdown",
                "kind": "combobox",
                "default_value": {"kind": "enum", "value": "Solid"},
                "labels": ["Solid", "Vertical Split", "Checker"],
            },
            {
                "id": "color",
                "name": "Primary Color",
                "control_type": "color_picker",
                "kind": "color",
                "default_value": WHITE,
            },
        ]
    return minimal(
        EffectDetailResponse,
        id=effect_id,
        name=effect_name(effect_id),
        description=f"Test {effect_name(effect_id).lower()}",
        author="Hypercolor",
        category="ambient",
        source="html",
        runnable=True,
        version="1.0.0",
        audio_reactive=False,
        tags=["test"],
        controls=controls,
        cover_image_url=(
            None if effect_id in EFFECTS_WITHOUT_ART else COVER_PATH.format(effect_id=effect_id)
        ),
    )


def device() -> JsonObject:
    return minimal(
        DeviceSummary,
        id="wled-studio",
        layout_device_id="wled:c8c9a33a9091",
        name="WLED - Studio",
        origin=minimal(DeviceOrigin, driver_id="wled", backend_id="wled", transport="network"),
        presentation=minimal(DriverPresentation, label="WLED", short_label="WLED"),
        status="known",
        brightness=100,
        firmware_version="0.15.0-b3",
        total_leds=275,
        segments=[
            minimal(SegmentSummary, id="zone_0", name="Main", led_count=275, topology="strip"),
        ],
    )


def scene_summary(*, scene_id: str = "scene-evening", name: str = "Evening") -> JsonObject:
    return minimal(SceneSummary, id=scene_id, name=name)


def activate_scene_response(scene_id: str, name: str) -> JsonObject:
    """Echo the activation the daemon reports back, ref block and all."""
    payload = minimal(ActivateSceneResponse, activated=True)
    payload["scene"] = {"id": scene_id, "name": name}
    return payload


def zone(
    effect_id: str,
    control_values: dict[str, Any],
    preset_id: str | None,
    *,
    brightness: float = 1.0,
    enabled: bool = True,
) -> JsonObject:
    layers: list[JsonObject] = []
    if effect_id:
        source: JsonObject = {
            "type": "effect",
            "effect_id": effect_id,
            "controls": {key: envelope(value) for key, value in control_values.items()},
        }
        if preset_id is not None:
            source["preset_id"] = preset_id
        layers.append({"id": PRIMARY_LAYER_ID, "source": source, "enabled": True})
    return minimal(
        ZoneResource,
        id=PRIMARY_ZONE_ID,
        name="Default zone",
        role="primary",
        brightness=brightness,
        enabled=enabled,
        layers=layers,
        members=[
            minimal(
                ZoneMember,
                id="member-1",
                device_id="wled:wled-studio",
                name="WLED - Studio",
                segment="zone_0",
            )
        ],
    )


def scene_document(zones: list[JsonObject], *, revision: int = 2) -> JsonObject:
    return minimal(
        SceneDocument,
        id="default",
        name="Default",
        kind="ephemeral",
        is_default=True,
        revision=revision,
        zones=zones,
        priority=50,
    )


def layout_summary() -> JsonObject:
    return minimal(
        LayoutSummary,
        id="default",
        name="Default Layout",
        zone_count=1,
        is_active=True,
    )


def layout() -> JsonObject:
    return minimal(
        SpatialLayout,
        id="default",
        name="Default Layout",
        canvas_width=640,
        canvas_height=480,
        version=1,
    )


def effect_preset() -> JsonObject:
    return minimal(
        EffectPresetSummary,
        id="preset-rainbow",
        name="Rainbow Soft",
        effect_id="rainbow",
        origin="bundled",
        editable=False,
        description="A softer bundled look",
        controls={"speed": {"kind": "float", "value": 60.0}},
        tags=["test"],
    )


def identity() -> JsonObject:
    return minimal(
        ServerInfo,
        instance_id="srv_e2e",
        instance_name="Hyperia",
        version="0.4.0",
        auth_required=False,
        device_count=1,
    )


def system_status(*, active_effect: str | None, brightness: int, paused: bool) -> JsonObject:
    status = minimal(
        SystemStatus,
        running=True,
        version="0.4.0",
        device_count=1,
        effect_count=2,
        scene_count=1,
        global_brightness=brightness,
        audio_available=True,
        capture_available=False,
        uptime_seconds=42,
        event_bus_subscribers=1,
        active_effect=active_effect,
        active_scene="Default",
    )
    status["render_loop"].update(
        {"state": "paused" if paused else "running", "fps_tier": "30fps", "total_frames": 123}
    )
    return status


def audio_devices() -> JsonObject:
    """The daemon always lists its three fallback sources, whatever the host has."""
    return {
        "current": "none",
        "devices": [
            {"id": "default", "name": "System default", "description": "Host default input"},
            {"id": "microphone", "name": "Microphone", "description": "First capture device"},
            {"id": "none", "name": "Disabled", "description": "No audio capture"},
        ],
    }


def diagnostics() -> JsonObject:
    return minimal(DiagnoseResponse)


def effect_name(effect_id: str) -> str:
    return _EFFECT_NAMES.get(effect_id, effect_id)


def resolve_effect_id(id_or_name: str) -> str:
    """Resolve an effect the way the daemon's routes do: by id, or loosely by name."""
    wanted = _lookup_key(id_or_name)
    return next(
        (known for known, name in _EFFECT_NAMES.items() if _lookup_key(name) == wanted),
        id_or_name,
    )


def _lookup_key(value: str) -> str:
    return "".join(character for character in value.lower() if character.isalnum())


def envelope(value: Any) -> JsonObject:
    """Wrap a Python scalar the way the daemon tags control values."""
    if isinstance(value, dict) and "kind" in value:
        return value
    if isinstance(value, bool):
        return {"kind": "bool", "value": value}
    if isinstance(value, int):
        return {"kind": "int", "value": value}
    if isinstance(value, float):
        return {"kind": "float", "value": value}
    if isinstance(value, str):
        return {"kind": "text", "value": value}
    msg = f"no control envelope for {value!r}"
    raise TypeError(msg)


def wire_control(control_id: str, name: str, default: float) -> JsonObject:
    return {
        "id": control_id,
        "name": name,
        "control_type": "slider",
        "kind": "number",
        "default_value": {"kind": "float", "value": default},
        "min": 0,
        "max": 100,
        "step": 1,
    }
