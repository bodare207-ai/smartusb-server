from typing import Dict
from fastapi import WebSocket


class ConnectionManager:
    def __init__(self):
        self.active = {}

    async def connect(self, device_id, ws):
        await ws.accept()
        self.active[device_id] = ws

    def disconnect(self, device_id):
        self.active.pop(device_id, None)

    async def send_command(self, device_id, command):
        ws = self.active.get(device_id)
        if ws:
            await ws.send_json({"type": "remote.command", "payload": command})

    async def broadcast_manifest_update(self):
        for ws in list(self.active.values()):
            try:
                await ws.send_json({"type": "sync.manifest.updated"})
            except Exception:
                pass


manager = ConnectionManager()