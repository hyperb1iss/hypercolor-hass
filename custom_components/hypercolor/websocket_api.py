"""WebSocket commands for dashboards."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from hypercolor.models import EffectSummary

from .covers import cover_path
from .runtime_data import loaded_entry

TYPE_CATALOG = "hypercolor/catalog"


@callback
def async_setup_websocket_api(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, websocket_catalog)


@websocket_api.websocket_command(
    {
        vol.Required("type"): TYPE_CATALOG,
        vol.Optional("entry_id"): str,
    }
)
@callback
def websocket_catalog(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Every effect the daemon can run, with what a picker needs to show it.

    Open to any signed-in user: choosing an effect is something the whole
    household does, and the catalog holds no house data.
    """
    try:
        entry = loaded_entry(hass, msg.get("entry_id"))
    except HomeAssistantError as exc:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, str(exc))
        return
    effects = entry.runtime_data.snapshot.catalog.effects
    connection.send_result(
        msg["id"],
        {
            "effects": [
                _effect_payload(effect, effects.label(effect.id)) for effect in effects.items
            ]
        },
    )


def _effect_payload(effect: EffectSummary, label: str | None) -> dict[str, Any]:
    return {
        "id": effect.id,
        # The same name the lights list in effect_list, so a picker can apply it.
        "name": label or effect.name,
        "category": str(effect.category),
        "tags": list(effect.tags) if isinstance(effect.tags, list) else [],
        "description": effect.description if isinstance(effect.description, str) else None,
        "audio_reactive": effect.audio_reactive is True,
        "cover": cover_path(effect.id, effect.cover_image_url),
    }
