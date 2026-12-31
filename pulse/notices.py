"""An optional notification on an existing outbound report. A hint grants no authority."""

import asyncio
from concurrent.futures import Future
import http.client
import json
import socket
import threading
from fastapi.responses import StreamingResponse

HEARTBEAT = 900


class Watches:
    """One asynchronous wait per quiet, connected PC. No open database transaction."""

    def __init__(self):
        self.lock = threading.Lock()
        self.active = {}

    def register(self, device):
        future = Future()
        with self.lock:
            old = self.active.get(device)
            self.active[device] = future
            if old and not old.done():
                old.set_result(False)
        return future

    def forget(self, device, future):
        with self.lock:
            if self.active.get(device) is future:
                self.active.pop(device)

    def notify(self, device):
        with self.lock:
            f = self.active.get(device)
            if f and not f.done():
                f.set_result(True)

    def response(self, device, future, ack):
        async def stream():
            try:
                yield json.dumps(ack, separators=(",", ":")).encode() + b"\n"
                waiter = asyncio.wrap_future(future)
                ready, _ = await asyncio.wait({waiter}, timeout=HEARTBEAT)
                if ready and waiter.result():
                    yield b"refresh\n"
            finally:
                self.forget(device, future)

        return StreamingResponse(
            stream(),
            media_type="application/x-ndjson",
            headers={"X-Accel-Buffering": "no", "X-DeskPulse-Watch": "1"},
        )


class Notice:
    """Receive only a fixed refresh marker. A broken stream falls back to the heartbeat."""

    def __init__(self, conn, response):
        self.sock = conn.sock
        self.ready = threading.Event()
        if self.sock is None:
            conn.close()
            return
        self.sock.settimeout(HEARTBEAT + 5)
        threading.Thread(
            target=self.listen,
            args=(conn, response, self.ready),
            name="fleet-notice",
            daemon=True,
        ).start()

    @staticmethod
    def listen(conn, response, ready):
        try:
            if response.readline(16) == b"refresh\n":
                ready.set()
        except (OSError, ValueError, http.client.HTTPException):
            pass
        finally:
            response.close()
            conn.close()

    def close(self):
        if self.sock is not None:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.sock = None

    def __del__(self):
        self.close()
