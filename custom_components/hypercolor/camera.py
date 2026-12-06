from __future__ import annotations

from homeassistant.components.camera import Camera
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from hypercolor.models import ZoneResource

from .entity import HypercolorEntity, hub_device_info, zone_preview_unique_id
from .previews import PREVIEW_FPS
from .runtime_data import HypercolorRuntimeData


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[HypercolorRuntimeData],
    async_add_entities: AddEntitiesCallback,
) -> None:
    runtime = entry.runtime_data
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
        async_add_entities(HypercolorZonePreviewCamera(entry, zone.id) for zone in fresh)

    _sync_zone_entities()
    entry.async_on_unload(runtime.coordinator.async_add_listener(_sync_zone_entities))


class HypercolorZonePreviewCamera(HypercolorEntity, Camera):
    """What a zone's lights are showing right now, as a small moving picture.

    Frames come from the preview hub, which talks to the daemon only while
    this camera is being watched.
    """

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_frame_interval = 1 / PREVIEW_FPS
    _attr_has_entity_name = True

    def __init__(self, entry: ConfigEntry[HypercolorRuntimeData], zone_id: str) -> None:
        HypercolorEntity.__init__(self, entry)
        Camera.__init__(self)
        runtime = entry.runtime_data
        self._zone_id = zone_id
        self.content_type = "image/jpeg"
        self._attr_device_info = hub_device_info(runtime, entry.data)
        self._attr_unique_id = zone_preview_unique_id(runtime.server.instance_id, zone_id)

    @property
    def available(self) -> bool:
        return (
            super().available
            and self._zone is not None
            and self._runtime.previews.supported is not False
        )

    @property
    def name(self) -> str:
        zone = self._zone
        return f"{zone.name} preview" if zone is not None else f"Zone {self._zone_id} preview"

    async def async_camera_image(
        self,
        width: int | None = None,
        height: int | None = None,
    ) -> bytes | None:
        return await self._runtime.previews.async_frame(self._zone_id)

    @property
    def _zone(self) -> ZoneResource | None:
        return self.snapshot.state.zone(self._zone_id)
