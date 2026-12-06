"""Live zone previews, fetched only while somebody is watching.

The daemon streams a small JPEG of each zone's canvas over its WebSocket
and encodes only the zones a subscriber names. The hub opens that stream
on the first request for a frame, narrows it to the zones being watched,
and closes it once nobody has asked for a while, so an idle dashboard
costs the daemon nothing.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Coroutine
from time import monotonic
from typing import Any, Protocol

from hypercolor.websocket import ZonePreviewData

_LOGGER = logging.getLogger(__name__)

PREVIEW_TOPIC = "zone_preview"
PREVIEW_FORMAT = "jpeg"
PREVIEW_FPS = 5
PREVIEW_WIDTH = 480
# How long a zone stays subscribed after its last request for a frame.
IDLE_AFTER_S = 15.0
FIRST_FRAME_TIMEOUT_S = 4.0
CONNECT_TIMEOUT_S = 10.0
_POLL_S = 1.0


class PreviewStream(Protocol):
    hello: Any

    async def connect(self) -> Any: ...

    async def subscribe(self, *topics: str, config: dict[str, Any] | None = None) -> Any: ...

    async def receive(self) -> object: ...

    async def disconnect(self) -> None: ...


class ZonePreviewHub:
    """Keeps the latest preview frame of every zone somebody is watching."""

    def __init__(
        self,
        stream_factory: Callable[[], PreviewStream],
        task_factory: Callable[[Coroutine[Any, Any, None]], asyncio.Task[None]],
        *,
        idle_after_s: float = IDLE_AFTER_S,
    ) -> None:
        self._stream_factory = stream_factory
        self._task_factory = task_factory
        self._idle_after_s = idle_after_s
        self._watched: dict[str, float] = {}
        self._frames: dict[str, bytes] = {}
        self._arrived: dict[str, asyncio.Event] = {}
        self._task: asyncio.Task[None] | None = None
        self.supported: bool | None = None
        """Whether the daemon offers zone previews; None until first asked."""

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def async_frame(
        self,
        zone_id: str,
        *,
        timeout_s: float = FIRST_FRAME_TIMEOUT_S,
    ) -> bytes | None:
        """The zone's newest frame, waiting briefly for the first one."""
        if self.supported is False:
            return None
        self._watched[zone_id] = monotonic()
        if not self.running:
            self._task = self._task_factory(self._run())
        if (frame := self._frames.get(zone_id)) is not None:
            return frame
        arrived = self._arrived.setdefault(zone_id, asyncio.Event())
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(arrived.wait(), timeout=timeout_s)
        return self._frames.get(zone_id)

    async def async_stop(self) -> None:
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._forget()

    async def _run(self) -> None:
        stream = self._stream_factory()
        try:
            hello = await asyncio.wait_for(stream.connect(), timeout=CONNECT_TIMEOUT_S)
            self.supported = PREVIEW_TOPIC in set(hello.capabilities)
            if not self.supported:
                return
            subscribed: frozenset[str] = frozenset()
            while watching := self._still_watched():
                if watching != subscribed:
                    await stream.subscribe(
                        PREVIEW_TOPIC,
                        config={
                            "fps": PREVIEW_FPS,
                            "format": PREVIEW_FORMAT,
                            "width": PREVIEW_WIDTH,
                            "zones": sorted(watching),
                        },
                    )
                    subscribed = watching
                try:
                    message = await asyncio.wait_for(stream.receive(), timeout=_POLL_S)
                except TimeoutError:
                    continue
                if isinstance(message, ZonePreviewData) and message.format == PREVIEW_FORMAT:
                    self._store(message.zone_id, bytes(message.pixels))
        except asyncio.CancelledError:
            raise
        except Exception:
            # A dropped stream is routine (daemon restart, network blip); the
            # next request for a frame starts a fresh one.
            _LOGGER.debug("Hypercolor zone preview stream ended", exc_info=True)
        finally:
            with contextlib.suppress(Exception):
                await stream.disconnect()
            self._forget()

    def _still_watched(self) -> frozenset[str]:
        cutoff = monotonic() - self._idle_after_s
        for zone_id in [zone for zone, seen in self._watched.items() if seen < cutoff]:
            del self._watched[zone_id]
            self._frames.pop(zone_id, None)
        return frozenset(self._watched)

    def _store(self, zone_id: str, frame: bytes) -> None:
        if zone_id not in self._watched:
            return
        self._frames[zone_id] = frame
        if (arrived := self._arrived.pop(zone_id, None)) is not None:
            arrived.set()

    def _forget(self) -> None:
        self._watched.clear()
        self._frames.clear()
        for arrived in self._arrived.values():
            arrived.set()
        self._arrived.clear()
