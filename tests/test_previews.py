from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from types import SimpleNamespace
from typing import Any

from hypercolor.websocket import ZonePreviewData

from custom_components.hypercolor.previews import ZonePreviewHub
from hypercolor import HypercolorClient
from tests.support.hypercolor_daemon import FakeHypercolorDaemon

pytest_plugins = ("tests.support.fixtures",)

STUDIO = "019efd66-8967-7cc3-9a61-2c13f8450945"
THEATER = "01a24a7f-e67b-778b-823e-ac90c0dbb442"


async def test_hub_talks_to_the_daemon_only_once_a_frame_is_wanted() -> None:
    streams: list[_Stream] = []
    hub = _hub(streams)

    assert streams == []
    assert hub.running is False

    frame = await hub.async_frame(STUDIO)

    assert frame == _jpeg(STUDIO, 1)
    assert len(streams) == 1
    assert streams[0].subscriptions == [
        {"fps": 5, "format": "jpeg", "width": 480, "zones": [STUDIO]},
    ]
    await hub.async_stop()


async def test_hub_widens_the_subscription_to_every_zone_being_watched() -> None:
    streams: list[_Stream] = []
    hub = _hub(streams)

    await hub.async_frame(STUDIO)
    theater = await hub.async_frame(THEATER)

    assert theater == _jpeg(THEATER, 1)
    assert len(streams) == 1
    assert [sorted(config["zones"]) for config in streams[0].subscriptions] == [
        [STUDIO],
        sorted([STUDIO, THEATER]),
    ]
    await hub.async_stop()


async def test_hub_serves_the_newest_frame_while_the_stream_runs() -> None:
    streams: list[_Stream] = []
    hub = _hub(streams)

    first = await hub.async_frame(STUDIO)
    streams[0].push(STUDIO, 2)
    await _settle()
    second = await hub.async_frame(STUDIO)

    assert first == _jpeg(STUDIO, 1)
    assert second == _jpeg(STUDIO, 2)
    await hub.async_stop()


async def test_hub_closes_the_stream_once_nobody_is_watching() -> None:
    streams: list[_Stream] = []
    hub = _hub(streams, idle_after_s=0.05)

    await hub.async_frame(STUDIO)
    await asyncio.sleep(0.1)
    streams[0].push(STUDIO, 2)
    await _settle()

    assert hub.running is False
    assert streams[0].disconnected is True

    again = await hub.async_frame(STUDIO)

    assert again == _jpeg(STUDIO, 1)
    assert len(streams) == 2
    await hub.async_stop()


async def test_hub_gives_up_on_a_daemon_that_has_no_zone_previews() -> None:
    streams: list[_Stream] = []
    hub = _hub(streams, capabilities=["events", "commands"])

    assert hub.supported is None

    frame = await hub.async_frame(STUDIO, timeout_s=0.5)
    again = await hub.async_frame(STUDIO, timeout_s=0.5)

    assert frame is None
    assert again is None
    assert hub.supported is False
    assert len(streams) == 1
    assert streams[0].subscriptions == []


async def test_hub_returns_nothing_when_no_frame_arrives_in_time() -> None:
    streams: list[_Stream] = []
    hub = _hub(streams, frames=False)

    frame = await hub.async_frame(STUDIO, timeout_s=0.05)

    assert frame is None
    assert hub.supported is True
    await hub.async_stop()


async def test_hub_recovers_after_the_stream_drops() -> None:
    streams: list[_Stream] = []
    hub = _hub(streams)

    await hub.async_frame(STUDIO)
    streams[0].fail()
    await _settle()

    assert hub.running is False

    frame = await hub.async_frame(STUDIO)

    assert frame == _jpeg(STUDIO, 1)
    assert len(streams) == 2
    await hub.async_stop()


async def test_hub_reads_the_daemons_binary_frames_through_the_real_client(
    fake_daemon: FakeHypercolorDaemon,
) -> None:
    async with HypercolorClient(host="127.0.0.1", port=fake_daemon.port) as client:
        hub = ZonePreviewHub(client.events, _spawn)

        frame = await hub.async_frame(THEATER)
        await hub.async_stop()

    assert frame == fake_daemon.preview_frame
    assert fake_daemon.preview_subscriptions == [
        {"fps": 5, "format": "jpeg", "width": 480, "zones": [THEATER]},
    ]


def _hub(
    streams: list[_Stream],
    *,
    capabilities: list[str] | None = None,
    frames: bool = True,
    idle_after_s: float = 30.0,
) -> ZonePreviewHub:
    def open_stream() -> _Stream:
        stream = _Stream(capabilities or ["events", "zone_preview"], frames=frames)
        streams.append(stream)
        return stream

    return ZonePreviewHub(open_stream, _spawn, idle_after_s=idle_after_s)


def _spawn(target: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
    return asyncio.create_task(target)


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


def _jpeg(zone_id: str, frame_number: int) -> bytes:
    return b"\xff\xd8\xff" + f"{zone_id}:{frame_number}".encode()


class _Stream:
    """A daemon event stream that answers each subscription with one frame per zone."""

    def __init__(self, capabilities: list[str], *, frames: bool) -> None:
        self.hello = SimpleNamespace(capabilities=capabilities)
        self.subscriptions: list[dict[str, Any]] = []
        self.disconnected = False
        self._frames = frames
        self._queue: asyncio.Queue[object] = asyncio.Queue()

    async def connect(self) -> Any:
        return self.hello

    async def subscribe(self, *topics: str, config: dict[str, Any] | None = None) -> Any:
        assert topics == ("zone_preview",)
        assert config is not None
        self.subscriptions.append(config)
        if self._frames:
            for zone_id in config["zones"]:
                self.push(zone_id, 1)

    async def receive(self) -> object:
        message = await self._queue.get()
        if isinstance(message, Exception):
            raise message
        return message

    async def disconnect(self) -> None:
        self.disconnected = True

    def push(self, zone_id: str, frame_number: int) -> None:
        self._queue.put_nowait(
            ZonePreviewData(
                scene_id="scene",
                zone_id=zone_id,
                frame_number=frame_number,
                timestamp_ms=0,
                width=4,
                height=3,
                format="jpeg",
                pixels=_jpeg(zone_id, frame_number),
            )
        )

    def fail(self) -> None:
        self._queue.put_nowait(RuntimeError("Hypercolor WebSocket connection closed"))
