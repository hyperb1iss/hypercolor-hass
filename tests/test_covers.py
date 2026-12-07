from __future__ import annotations

from collections.abc import Awaitable, Callable

import pytest
from aiohttp.test_utils import TestClient
from homeassistant.core import HomeAssistant

from custom_components.hypercolor.covers import cover_path
from tests.support.hass import setup_entry
from tests.support.hypercolor_daemon import FakeHypercolorDaemon
from tests.support.hypercolor_payloads import (
    COVER_BYTES,
    COVER_PATH,
    HA_COVER_PATH,
    SOLID_COLOR_ID,
)

pytest_plugins = ("tests.support.fixtures",)

type ClientFactory = Callable[[], Awaitable[TestClient]]


def test_cover_path_is_a_home_assistant_path_stamped_with_the_art_version() -> None:
    assert cover_path("rainbow", COVER_PATH.format(effect_id="rainbow")) == (
        HA_COVER_PATH.format(effect_id="rainbow")
    )
    assert cover_path("rainbow", "/api/v1/effects/rainbow/cover") == (
        "/api/hypercolor/cover/rainbow"
    )


@pytest.mark.parametrize("daemon_cover_url", [None, "", 0])
def test_cover_path_is_none_for_an_effect_without_art(daemon_cover_url: object) -> None:
    assert cover_path(SOLID_COLOR_ID, daemon_cover_url) is None


async def test_cover_view_relays_the_daemons_art_without_a_login(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_daemon: FakeHypercolorDaemon,
    hass_client_no_auth: ClientFactory,
) -> None:
    entry = await setup_entry(hass, port=fake_daemon.port)
    client = await hass_client_no_auth()

    response = await client.get(HA_COVER_PATH.format(effect_id="rainbow"))

    assert response.status == 200
    assert response.content_type == "image/webp"
    assert await response.read() == COVER_BYTES
    assert response.headers["Cache-Control"] == "public, max-age=31536000, immutable"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    etag = response.headers["ETag"]

    unchanged = await client.get(
        HA_COVER_PATH.format(effect_id="rainbow"),
        headers={"If-None-Match": etag},
    )
    unversioned = await client.get("/api/hypercolor/cover/rainbow")

    assert unchanged.status == 304
    assert await unchanged.read() == b""
    assert unversioned.status == 200
    assert unversioned.headers["Cache-Control"] == "public, max-age=3600"
    assert fake_daemon.cover_requests == ["rainbow"]
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    "path",
    [
        f"/api/hypercolor/cover/{SOLID_COLOR_ID}",
        "/api/hypercolor/cover/not-an-effect",
        "/api/hypercolor/cover/9fccf8f8-5bc9-47e2-abde-f18d00733146",
    ],
)
async def test_cover_view_only_asks_the_daemon_for_effects_it_lists_with_art(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_daemon: FakeHypercolorDaemon,
    hass_client_no_auth: ClientFactory,
    path: str,
) -> None:
    entry = await setup_entry(hass, port=fake_daemon.port)
    client = await hass_client_no_auth()

    response = await client.get(path)

    assert response.status == 404
    assert fake_daemon.cover_requests == []
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_cover_view_refuses_to_relay_anything_but_an_image(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_daemon: FakeHypercolorDaemon,
    hass_client_no_auth: ClientFactory,
) -> None:
    fake_daemon.cover_content_type = "image/svg+xml"
    entry = await setup_entry(hass, port=fake_daemon.port)
    client = await hass_client_no_auth()

    response = await client.get("/api/hypercolor/cover/rainbow")

    assert response.status == 502
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_cover_view_is_not_found_once_the_daemon_is_unloaded(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_daemon: FakeHypercolorDaemon,
    hass_client_no_auth: ClientFactory,
) -> None:
    entry = await setup_entry(hass, port=fake_daemon.port)
    client = await hass_client_no_auth()
    assert await hass.config_entries.async_unload(entry.entry_id)

    response = await client.get("/api/hypercolor/cover/rainbow")

    assert response.status == 404
