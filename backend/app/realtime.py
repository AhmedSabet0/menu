"""In-memory WebSocket hub, one room per tenant.

Works with a single uvicorn worker. To scale horizontally, replace the
broadcast with Redis pub/sub (same interface).
"""
import asyncio
import json
from collections import defaultdict

from fastapi import WebSocket


class Hub:
    def __init__(self) -> None:
        self.rooms: dict[int, set[WebSocket]] = defaultdict(set)

    async def connect(self, tenant_id: int, ws: WebSocket) -> None:
        await ws.accept()
        self.rooms[tenant_id].add(ws)

    def disconnect(self, tenant_id: int, ws: WebSocket) -> None:
        self.rooms[tenant_id].discard(ws)

    async def broadcast(self, tenant_id: int, event: str, data: dict) -> None:
        message = json.dumps({"event": event, "data": data}, default=str)
        dead = []
        for ws in list(self.rooms.get(tenant_id, ())):
            try:
                await asyncio.wait_for(ws.send_text(message), timeout=3)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(tenant_id, ws)


hub = Hub()
