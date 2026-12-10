"""Real-time WebSocket endpoints for dashboard telemetry and log streaming."""

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.websocket.manager import WebSocketConnectionManager

router = APIRouter(prefix="/ws", tags=["WebSockets"])


async def _handle_ws_channel(websocket: WebSocket, channel: str) -> None:
    manager: WebSocketConnectionManager = websocket.app.state.ws_manager
    await manager.connect(websocket, channel=channel)
    try:
        while True:
            msg = await websocket.receive_text()
            if msg.strip().lower() == "ping":
                await websocket.send_json({"event_type": "pong", "channel": channel})
    except WebSocketDisconnect:
        await manager.disconnect(websocket, channel=channel)
    except Exception:
        await manager.disconnect(websocket, channel=channel)


@router.websocket("/dashboard")
async def dashboard_websocket(websocket: WebSocket) -> None:
    """Stream agent status changes, workflow progress, heartbeats, logs, and failure alerts."""
    await _handle_ws_channel(websocket, "dashboard")


@router.websocket("/logs")
async def logs_websocket(websocket: WebSocket) -> None:
    """Stream normalized centralized logs in real time."""
    await _handle_ws_channel(websocket, "logs")
