"""Keep a temporary look above each zone's complete layer stack."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from homeassistant.exceptions import ServiceValidationError

from hypercolor import scene_fence
from hypercolor.models import ComposedScene, ComposeSceneRequest, ComposeZone, SceneDocument

from .color import rgb_to_hex
from .runtime_data import HypercolorRuntimeData

type Target = dict[str, Any]


def _zone(runtime: HypercolorRuntimeData, target: Target) -> ComposeZone:
    data = target["data"]
    zone = ComposeZone(zone=target["zone_id"], enabled=target["service"] == "light.turn_on")
    if "brightness_pct" in data:
        zone.brightness = data["brightness_pct"]
    if "effect" in data:
        zone.effect = runtime.snapshot.catalog.effects.resolve(data["effect"])
    if "rgb_color" in data:
        zone.color = rgb_to_hex(data["rgb_color"])
    return zone


@dataclass(frozen=True, slots=True)
class TemporaryScene:
    """One named, snapshot-locked scene for only the selected zones on this hub."""

    entry_id: str
    instance_id: str
    scene_id: str
    plan: ComposedScene

    @classmethod
    async def compose(
        cls,
        entry_id: str,
        runtime: HypercolorRuntimeData,
        targets: list[Target],
        name: str,
        *,
        preview: bool,
    ) -> TemporaryScene | None:
        request = ComposeSceneRequest(
            name=f"{name} (temporary {uuid4().hex[:8]})",
            zones=[_zone(runtime, target) for target in targets],
            preview=True,
        )
        plan = await runtime.client.compose_scene(request)
        if {z.id for z in plan.zones} != {z.zone for z in request.zones}:
            raise ServiceValidationError("Preview selected different zones.")
        if preview:
            return None
        request.preview = False
        request.run_epoch = plan.run_epoch
        request.revision = plan.revision
        saved = await runtime.client.compose_scene(request)
        if not isinstance(saved.scene_id, str):
            raise ServiceValidationError("No scene created.")
        for target in targets:
            target.update(scene_id=saved.scene_id, scene_name=saved.name)
        return cls(entry_id, runtime.server.instance_id, saved.scene_id, saved)

    async def activate(self, runtime: HypercolorRuntimeData) -> None:
        await runtime.async_mutate(
            lambda: runtime.client.activate_scene(
                self.scene_id,
                zones=[z.id for z in self.plan.zones],
                if_match=f"{self.plan.run_epoch}:{self.plan.revision}",
            )
        )

    async def restore(self, runtime: HypercolorRuntimeData, targets: list[Target]) -> None:
        if runtime.server.instance_id != self.instance_id:
            raise ServiceValidationError("The Hypercolor instance changed.")
        client = runtime.client
        live = await client.get_live_scene()
        # A user may have adopted the scene, even while another scene covers
        # it. Never remove a renamed, unlocked, or re-scoped library entry.
        scene = next((s for s in await client.get_scenes() if s.id == self.scene_id), None)
        if (
            not scene
            or scene.name != self.plan.name
            or scene.mutation_mode != "snapshot"
            or set(scene.covers or []) != {z.id for z in self.plan.zones}
        ):
            for target in targets:
                target.update(status="skipped", reason="changed", scene_retained=bool(scene))
            return
        release = self._releasable(live, targets)
        if not release:
            return
        fence = scene_fence(live)
        if len(release) == len(self.plan.zones):
            await runtime.async_mutate(lambda: client.delete_scene(self.scene_id, if_match=fence))
        else:
            await runtime.async_mutate(
                lambda: client.deactivate_scene(scene=self.scene_id, zones=release, if_match=fence)
            )

    def _releasable(self, live: SceneDocument, targets: list[Target]) -> list[str]:
        zones = {z.id: z for z in live.zones}
        original = {z.id: z for z in self.plan.zones}
        release = []
        for target in targets:
            target.update(scene_id=self.scene_id, scene_name=self.plan.name)
            zone_id = target["zone_id"]
            zone = zones.get(zone_id)
            if not zone:
                target.update(status="skipped", reason="missing_zone")
                continue
            planned = original[zone_id]
            if not zone.scene or zone.scene.id != self.scene_id:
                # A different scene may be covering ours. Remove just our entry
                # beneath it so the expired look cannot come back later.
                target.update(status="skipped", reason="changed")
            elif zone.enabled != planned.enabled or not math.isclose(
                # When the look only switched power, the original level
                # survives at full precision. The plan rounds to percent.
                zone.brightness,
                planned.brightness / 100,
                abs_tol=0.000001 if planned.enabled else 0.005001,
            ):
                # The dial belongs to this stack entry. Taking it off would
                # erase the user's edit, so leave their scene on this zone.
                target.update(status="skipped", reason="changed", scene_retained=True)
                continue
            release.append(zone_id)

        return release
