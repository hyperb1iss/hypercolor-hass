from __future__ import annotations

from typing import Any

from pytest_homeassistant_custom_component.common import MockConfigEntry

type ClientCall = tuple[str, tuple[Any, ...], dict[str, Any]]

_ZONE_WRITES = ("apply_effect", "patch_layer_controls", "update_zone")


def record_zone_writes(entry: MockConfigEntry) -> list[ClientCall]:
    """Log every client call that changes a zone, in order, and still send it."""
    client = entry.runtime_data.client
    calls: list[ClientCall] = []

    def recorded(name: str) -> Any:
        send = getattr(client, name)

        async def call(*args: Any, **kwargs: Any) -> Any:
            calls.append((name, args, kwargs))
            return await send(*args, **kwargs)

        return call

    for name in _ZONE_WRITES:
        setattr(client, name, recorded(name))
    return calls
