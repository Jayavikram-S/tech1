"""WebSocket connection manager and real-time event broadcaster."""

import asyncio
from datetime import datetime, timezone
from typing import Any

from fastapi import WebSocket

from app.core.logging import get_logger

logger = get_logger("nexus.websocket")


class WebSocketConnectionManager:
    """Manages active WebSocket clients per channel and broadcasts structured JSON events."""

    def __init__(self) -> None:
        self._channels: dict[str, set[WebSocket]] = {}
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket, *, channel: str = "dashboard") -> None:
        """Accept a WebSocket connection and subscribe it to a named channel."""
        await websocket.accept()
        async with self._lock:
            self._channels.setdefault(channel, set()).add(websocket)
        logger.info(
            "WebSocket connected channel=%s active=%s",
            channel,
            len(self._channels.get(channel, ())),
        )

    async def disconnect(self, websocket: WebSocket, *, channel: str = "dashboard") -> None:
        """Remove a WebSocket connection from a channel."""
        async with self._lock:
            clients = self._channels.get(channel)
            if clients is not None:
                clients.discard(websocket)
                if not clients:
                    self._channels.pop(channel, None)
        logger.info("WebSocket disconnected channel=%s", channel)

    def active_connections(self, channel: str | None = None) -> int:
        """Return active WebSocket client count for a channel or across all channels."""
        if channel is not None:
            return len(self._channels.get(channel, ()))
        return sum(len(clients) for clients in self._channels.values())

    async def broadcast(
        self,
        channel: str,
        event_type: str,
        data: dict[str, Any],
    ) -> int:
        """Send a standardized JSON event to all clients subscribed to `channel`."""
        async with self._lock:
            clients = list(self._channels.get(channel, ()))

        if not clients:
            return 0

        envelope = {
            "event_type": event_type,
            "channel": channel,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": data,
        }

        delivered = 0
        dead_clients: list[WebSocket] = []
        for ws in clients:
            try:
                await ws.send_json(envelope)
                delivered += 1
            except Exception:
                dead_clients.append(ws)

        if dead_clients:
            async with self._lock:
                channel_set = self._channels.get(channel)
                if channel_set is not None:
                    for ws in dead_clients:
                        channel_set.discard(ws)
                    if not channel_set:
                        self._channels.pop(channel, None)

        return delivered

    async def broadcast_many(
        self,
        channels: list[str],
        event_type: str,
        data: dict[str, Any],
    ) -> int:
        """Broadcast an event across multiple channels."""
        total = 0
        for ch in channels:
            total += await self.broadcast(ch, event_type, data)
        return total
