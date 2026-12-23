from __future__ import annotations

import contextlib
from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from hypercolor import HypercolorConflictError
from hypercolor.models import (
    ControlDefinition,
    ControlType,
    DeviceSummary,
    EffectSummary,
    ZoneResource,
)

from .brightness import daemon_to_ha, fraction_to_ha, ha_to_daemon, ha_to_fraction
from .color import (
    SOLID_COLOR_CONTROL,
    SOLID_COLOR_EFFECT_ID,
    RgbColor,
    rgb_to_hex,
    solid_color,
    zone_fill,
)
from .const import DOMAIN
from .entity import (
    HypercolorDeviceEntity,
    HypercolorEntity,
    add_configured_device_entities,
    hub_device_info,
    zone_preview_unique_id,
)
from .models import (
    ActiveEffect,
    CatalogIndex,
    EffectLayer,
    control_scalar,
    device_enabled,
    effect_layer,
    zone_role,
)
from .runtime_data import HypercolorRuntimeData

_CONTROL_KINDS = {
    ControlType.TOGGLE: "boolean",
    ControlType.COLOR_PICKER: "color",
    ControlType.GRADIENT_EDITOR: "color",
    ControlType.DROPDOWN: "enum",
    ControlType.SLIDER: "number",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[HypercolorRuntimeData],
    async_add_entities: AddEntitiesCallback,
) -> None:
    runtime = entry.runtime_data
    entities: list[LightEntity] = [HypercolorMasterLight(entry)]
    async_add_entities(entities)
    add_configured_device_entities(entry, async_add_entities, HypercolorDeviceLight)

    known_zone_ids: set[str] = set()

    @callback
    def _sync_zone_entities() -> None:
        fresh = [
            zone
            for zone in runtime.snapshot.state.renderable_zones
            if zone.id not in known_zone_ids
        ]
        if not fresh:
            return
        known_zone_ids.update(zone.id for zone in fresh)
        async_add_entities(HypercolorZoneLight(entry, zone.id) for zone in fresh)

    _sync_zone_entities()
    entry.async_on_unload(runtime.coordinator.async_add_listener(_sync_zone_entities))


class HypercolorMasterLight(HypercolorEntity, LightEntity):
    _attr_color_mode = ColorMode.BRIGHTNESS
    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_features = LightEntityFeature.EFFECT

    def __init__(self, entry: ConfigEntry[HypercolorRuntimeData]) -> None:
        super().__init__(entry)
        runtime = entry.runtime_data
        self._attr_device_info = hub_device_info(runtime, entry.data)
        self._attr_supported_color_modes = {ColorMode.BRIGHTNESS}
        self._attr_unique_id = f"{runtime.server.instance_id}:master"
        self._last_effect_id, self._last_preset_id = self._running_effect_ref()

    @callback
    def _handle_coordinator_update(self) -> None:
        effect_id, preset_id = self._running_effect_ref()
        if effect_id:
            self._last_effect_id = effect_id
            self._last_preset_id = preset_id
        super()._handle_coordinator_update()

    def _running_effect_ref(self) -> tuple[str | None, str | None]:
        state = self.snapshot.state
        return state.active_effect_id, state.active_preset_id

    @property
    def brightness(self) -> int:
        return fraction_to_ha(self.snapshot.state.brightness)

    @property
    def effect(self) -> str | None:
        state = self.snapshot.state
        return (
            self.snapshot.catalog.effects.label(state.active_effect_id) or state.active_effect_name
        )

    @property
    def effect_list(self) -> list[str]:
        return self.snapshot.catalog.effects.options

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        state = self.snapshot.state
        summary = self.snapshot.active_effect_summary
        cover_image_url = state.active_effect_cover_image_url
        return {
            "active_effect": state.active_effect_name,
            "active_effect_id": state.active_effect_id,
            "active_preset_id": state.active_preset_id,
            "active_effect_cover_image_url": cover_image_url,
            "device_count": state.status.device_count,
            "effect_image": cover_image_url,
            "scene_count": state.status.scene_count,
            "active_scene": state.scene.name,
            "active_scene_id": state.scene.id,
            "zone_count": len(state.renderable_zones),
            **effect_metadata(summary),
            "effect_controls": effect_controls_payload(state.active_effect),
        }

    @property
    def is_on(self) -> bool:
        state = self.snapshot.state
        return state.active_effect_id is not None and not state.paused

    async def async_turn_on(self, **kwargs: Any) -> None:
        async def operation() -> None:
            client = self._runtime.client
            if ATTR_BRIGHTNESS in kwargs:
                await client.set_brightness(ha_to_fraction(int(kwargs[ATTR_BRIGHTNESS])))

            effect = kwargs.get(ATTR_EFFECT)
            if effect:
                await client.apply_effect(self.snapshot.catalog.effects.resolve(str(effect)))
            elif self.snapshot.state.paused:
                await client.resume_rendering()
            elif not self.is_on and (
                resume := self._last_effect_id or first_id(self.snapshot.catalog.effects)
            ):
                preset = self._last_preset_id if resume == self._last_effect_id else None
                if preset is not None:
                    await client.apply_effect_preset(resume, preset)
                else:
                    await client.apply_effect(resume)

        await self._runtime.async_mutate(operation)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._runtime.async_mutate(self._runtime.client.pause_rendering)


class HypercolorDeviceLight(HypercolorDeviceEntity, LightEntity):
    _attr_color_mode = ColorMode.BRIGHTNESS
    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, entry: ConfigEntry[HypercolorRuntimeData], device: DeviceSummary) -> None:
        super().__init__(entry, device)
        runtime = entry.runtime_data
        self._attr_supported_color_modes = {ColorMode.BRIGHTNESS}
        self._attr_unique_id = f"{runtime.server.instance_id}:device:{self._device_id}:light"

    @property
    def brightness(self) -> int | None:
        return daemon_to_ha(device.brightness) if (device := self._device) is not None else None

    @property
    def is_on(self) -> bool | None:
        return device_enabled(device) if (device := self._device) is not None else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        brightness = (
            ha_to_daemon(int(kwargs[ATTR_BRIGHTNESS])) if ATTR_BRIGHTNESS in kwargs else None
        )

        async def operation() -> None:
            await self._runtime.client.update_device(
                self._device_id,
                enabled=True,
                brightness=brightness,
            )

        await self._runtime.async_mutate(operation)

    async def async_turn_off(self, **kwargs: Any) -> None:
        async def operation() -> None:
            await self._runtime.client.update_device(self._device_id, enabled=False)

        await self._runtime.async_mutate(operation)


class HypercolorZoneLight(HypercolorEntity, LightEntity):
    _attr_has_entity_name = True
    _attr_supported_features = LightEntityFeature.EFFECT

    def __init__(self, entry: ConfigEntry[HypercolorRuntimeData], zone_id: str) -> None:
        super().__init__(entry)
        runtime = entry.runtime_data
        self._zone_id = zone_id
        self._attr_device_info = hub_device_info(runtime, entry.data)
        self._attr_unique_id = f"{runtime.server.instance_id}:zone:{zone_id}"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self.hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED,
                self._camera_registry_updated,
            )
        )

    @callback
    def _camera_registry_updated(self, event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        """Keep preview_entity true as cameras are registered, renamed or disabled.

        The preview camera is set up beside this light, in no fixed order,
        and its entity id is the registry's to assign and the user's to
        change.
        """
        if event.data["entity_id"].startswith(f"{Platform.CAMERA}."):
            self.async_write_ha_state()

    @property
    def available(self) -> bool:
        return super().available and self._zone is not None

    @property
    def name(self) -> str:
        return zone.name if (zone := self._zone) is not None else f"Zone {self._zone_id}"

    @property
    def brightness(self) -> int | None:
        return fraction_to_ha(zone.brightness) if (zone := self._zone) is not None else None

    @property
    def supported_color_modes(self) -> set[ColorMode]:
        # RGB carries brightness with it. Home Assistant refuses BRIGHTNESS
        # beside any other mode in this set.
        return {ColorMode.RGB} if self._supports_color else {ColorMode.BRIGHTNESS}

    @property
    def color_mode(self) -> ColorMode:
        """RGB exactly while the zone shows one color.

        Home Assistant lets a color light report BRIGHTNESS only while it
        names an effect. A lit zone with no effect at all has neither, which
        leaves UNKNOWN.
        """
        if self.rgb_color is not None:
            return ColorMode.RGB
        if self._supports_color and self._effect_layer is None:
            return ColorMode.UNKNOWN
        return ColorMode.BRIGHTNESS

    @property
    def rgb_color(self) -> RgbColor | None:
        if not self._supports_color:
            return None
        return solid_color(self.snapshot.state.zone_effect(self._zone_id)) or zone_fill(self._zone)

    @property
    def is_on(self) -> bool | None:
        return zone.enabled if (zone := self._zone) is not None else None

    @property
    def effect(self) -> str | None:
        layer = self._effect_layer
        if layer is None:
            return None
        return self.snapshot.catalog.effects.label(layer.effect_id) or layer.effect_id

    @property
    def effect_list(self) -> list[str]:
        return self.snapshot.catalog.effects.options

    @property
    def capability_attributes(self) -> dict[str, Any]:
        # HA omits extra state attributes when a zone becomes unavailable.
        zone = self._zone
        return {
            **super().capability_attributes,
            "zone_id": self._zone_id,
            "role": zone_role(zone) if zone is not None else None,
        }

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        zone = self._zone
        layer = self._effect_layer
        scene = zone.scene if zone is not None else None
        running = self.snapshot.state.zone_effect(self._zone_id)
        summary = (
            self.snapshot.catalog.effects.by_id.get(layer.effect_id) if layer is not None else None
        )
        return {
            "effect_id": layer.effect_id if layer is not None else None,
            "preset_id": layer.preset_id if layer is not None else None,
            "layer_count": len(zone.layers) if zone is not None else None,
            "member_count": len(zone.members) if zone is not None else None,
            "scene_id": scene.id if scene else self.snapshot.state.scene.id,
            **effect_metadata(summary),
            "effect_controls": effect_controls_payload(running),
            "effect_image": running.cover_image_url if running is not None else None,
            "preview_entity": self._preview_entity_id,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        brightness = (
            ha_to_fraction(int(kwargs[ATTR_BRIGHTNESS])) if ATTR_BRIGHTNESS in kwargs else None
        )
        effect = kwargs.get(ATTR_EFFECT)
        rgb_color = kwargs.get(ATTR_RGB_COLOR)

        async def operation() -> None:
            client = self._runtime.client
            effect_id = self.snapshot.catalog.effects.resolve(str(effect)) if effect else None
            # An effect wins over a color sent with it, except Solid Color,
            # which takes it: restoring a solid zone from a Home Assistant
            # scene sends both.
            fill = rgb_color is not None and effect_id in {None, SOLID_COLOR_EFFECT_ID}
            content_id = SOLID_COLOR_EFFECT_ID if fill else effect_id
            if brightness is not None and content_id is not None:
                # Send level and content together so a dim look never flashes
                # at the old level, even when the zone already shows a solid.
                await client.apply_effect(
                    content_id,
                    controls={SOLID_COLOR_CONTROL: rgb_to_hex(rgb_color)} if fill else None,
                    zone=self._zone_id,
                    brightness=brightness,
                    enabled=True,
                )
            elif fill:
                await self._async_fill(rgb_color)
            elif effect_id is not None:
                await client.apply_effect(effect_id, zone=self._zone_id)
            elif brightness is not None or not self.is_on:
                await client.update_zone(
                    self._zone_id, brightness=brightness, enabled=True if not self.is_on else None
                )

        await self._runtime.async_mutate(operation)

    async def _async_fill(self, rgb_color: RgbColor) -> None:
        """Show one color, recoloring in place while the zone already shows one.

        Dragging a color wheel sends a stream of these, and applying would
        load the effect again for each. The daemon refuses to recolor a layer
        of a locked scene, and applying takes the zone off that scene instead.
        """
        client = self._runtime.client
        controls = {SOLID_COLOR_CONTROL: rgb_to_hex(rgb_color)}
        layer = self._effect_layer
        if self.is_on and self.rgb_color is not None and layer is not None:
            with contextlib.suppress(HypercolorConflictError):
                await client.patch_layer_controls(self._zone_id, layer.layer_id, controls)
                return
        await client.apply_effect(SOLID_COLOR_EFFECT_ID, controls=controls, zone=self._zone_id)

    async def async_turn_off(self, **kwargs: Any) -> None:
        async def operation() -> None:
            await self._runtime.client.update_zone(self._zone_id, enabled=False)

        await self._runtime.async_mutate(operation)

    @property
    def _zone(self) -> ZoneResource | None:
        return self.snapshot.state.zone(self._zone_id)

    @property
    def _supports_color(self) -> bool:
        return SOLID_COLOR_EFFECT_ID in self.snapshot.catalog.effects.by_id

    @property
    def _preview_entity_id(self) -> str | None:
        """The camera showing this zone's live frame, unless it was disabled."""
        registry = er.async_get(self.hass)
        entity_id = registry.async_get_entity_id(
            Platform.CAMERA,
            DOMAIN,
            zone_preview_unique_id(self._runtime.server.instance_id, self._zone_id),
        )
        if entity_id is None:
            return None
        preview = registry.async_get(entity_id)
        return entity_id if preview is not None and not preview.disabled else None

    @property
    def _effect_layer(self) -> EffectLayer | None:
        zone = self._zone
        return effect_layer(zone) if zone is not None else None


def effect_metadata(effect: EffectSummary | None) -> dict[str, Any]:
    return {
        "effect_description": effect.description if effect is not None else None,
        "effect_publisher": effect.author if effect is not None else None,
        "effect_audio_reactive": effect.audio_reactive is True if effect is not None else False,
        "effect_tags": list(effect.tags) if effect is not None else [],
        "effect_category": str(effect.category) if effect is not None else None,
        "effect_version": effect.version if effect is not None else None,
    }


def effect_controls_payload(active_effect: ActiveEffect | None) -> list[dict[str, Any]]:
    if active_effect is None:
        return []
    return [
        _control_payload(control, active_effect.control_values.get(control_id(control)))
        for control in active_effect.controls
    ]


def control_id(control: ControlDefinition) -> str:
    return control.id if isinstance(control.id, str) else control.name


def _control_payload(control: ControlDefinition, live_value: Any) -> dict[str, Any]:
    value = control_scalar(live_value)
    if value is None:
        value = control_scalar(control.default_value)
    payload = {
        "id": control_id(control),
        "label": control.name,
        "kind": _canonical_control_kind(control),
        "min": _number_or_none(control.min_),
        "max": _number_or_none(control.max_),
        "step": _number_or_none(control.step),
        "value": value,
    }
    if isinstance(control.labels, list):
        payload["options"] = list(control.labels)
    return payload


def _canonical_control_kind(control: ControlDefinition) -> str:
    kind = _CONTROL_KINDS.get(control.control_type)
    if kind is not None:
        return kind
    return "enum" if isinstance(control.labels, list) and control.labels else "other"


def _number_or_none(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


def first_id(index: CatalogIndex[EffectSummary]) -> str | None:
    return index.items[0].id if index.items else None
