"""Effect cover art, served through Home Assistant.

A dashboard cannot load art straight from the daemon: the daemon speaks
plain HTTP on the local network, so the image is blocked on an HTTPS
dashboard and unreachable away from home. This view relays it.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, quote, urlsplit

from aiohttp import web
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from hypercolor import HypercolorError, HypercolorNotFoundError

from .const import DOMAIN

if TYPE_CHECKING:
    from .runtime_data import HypercolorRuntimeData

COVER_URL = "/api/hypercolor/cover/{effect_id}"

# Art only. SVG and HTML can carry script, and this view answers on Home
# Assistant's own origin without a login.
_IMAGE_TYPES = frozenset({"image/avif", "image/gif", "image/jpeg", "image/png", "image/webp"})
_VERSIONED_CACHE = "public, max-age=31536000, immutable"
_UNVERSIONED_CACHE = "public, max-age=3600"


@dataclass(frozen=True, slots=True)
class CachedCover:
    source: str
    data: bytes
    content_type: str
    etag: str


def cover_path(effect_id: str, daemon_cover_url: object) -> str | None:
    """The Home Assistant path for an effect's cover, or None when it has none.

    The daemon stamps its cover URL with a content hash; carrying it over
    lets a browser keep the image until the art itself changes.
    """
    if not isinstance(daemon_cover_url, str) or not daemon_cover_url:
        return None
    path = COVER_URL.format(effect_id=quote(effect_id, safe=""))
    version = parse_qs(urlsplit(daemon_cover_url).query).get("v", [""])[0]
    return f"{path}?v={quote(version[:16], safe='')}" if version else path


class HypercolorCoverView(HomeAssistantView):
    """Relay an effect's cover image from the daemon that owns the effect."""

    url = COVER_URL
    name = "api:hypercolor:cover"
    # An <img> cannot send a bearer token, and effect art is not house data.
    requires_auth = False

    async def get(self, request: web.Request, effect_id: str) -> web.Response:
        hass = request.app[KEY_HASS]
        owner = _effect_owner(hass, effect_id)
        if owner is None:
            raise web.HTTPNotFound
        runtime, source = owner
        cover = runtime.covers.get(effect_id)
        if cover is None or cover.source != source:
            cover = await _fetch_cover(runtime, effect_id, source)
            runtime.covers[effect_id] = cover
        headers = {
            "Cache-Control": _VERSIONED_CACHE if request.query.get("v") else _UNVERSIONED_CACHE,
            "ETag": cover.etag,
            "X-Content-Type-Options": "nosniff",
        }
        if cover.etag in request.headers.get("If-None-Match", ""):
            return web.Response(status=304, headers=headers)
        return web.Response(body=cover.data, content_type=cover.content_type, headers=headers)


def _effect_owner(
    hass: HomeAssistant,
    effect_id: str,
) -> tuple[HypercolorRuntimeData, str] | None:
    """Find the loaded daemon whose catalog lists this effect with a cover.

    Only ids a daemon itself advertises are ever requested from it, so the
    path segment cannot steer the request anywhere else.
    """
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is not ConfigEntryState.LOADED:
            continue
        runtime: HypercolorRuntimeData = entry.runtime_data
        effect = runtime.snapshot.catalog.effects.by_id.get(effect_id)
        if effect is not None and isinstance(effect.cover_image_url, str):
            return runtime, effect.cover_image_url
    return None


async def _fetch_cover(
    runtime: HypercolorRuntimeData,
    effect_id: str,
    source: str,
) -> CachedCover:
    try:
        image = await runtime.client.get_effect_cover_image(effect_id)
    except HypercolorNotFoundError as exc:
        raise web.HTTPNotFound from exc
    except HypercolorError as exc:
        raise web.HTTPBadGateway from exc
    if image.content_type not in _IMAGE_TYPES:
        raise web.HTTPBadGateway
    return CachedCover(
        source=source,
        data=image.data,
        content_type=image.content_type,
        etag=f'"{sha256(image.data).hexdigest()[:32]}"',
    )
