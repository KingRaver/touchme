"""The bridge's WebSocket event stream, buffered until a tool call reads it.

MCP gives a server no way to put something in front of the model unasked, so the bridge pushes
to this process and `td_get_events` hands over what has arrived.
"""

from __future__ import annotations

import json
import threading
from collections import deque
from typing import Any
from urllib.parse import urlsplit

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from td_mcp.client import BridgeClient, check_api_version, read_token
from td_mcp.errors import BridgeError

MAX_BUFFERED = 500
_CONNECT_TIMEOUT_S = 10.0


def _events_url(base_url: str) -> str:
    parts = urlsplit(base_url)
    return f"{'wss' if parts.scheme == 'https' else 'ws'}://{parts.netloc}/events"


class EventStream:
    """One subscription, opened on the first read and reopened after it drops."""

    def __init__(self) -> None:
        self._ready = threading.Condition()
        self._events: deque[dict[str, Any]] = deque()
        self._dropped = 0
        self._socket: Any = None
        self._connecting = threading.Lock()

    def read(self, wait_s: float = 0) -> dict[str, Any]:
        """Take what has arrived. With `wait_s`, wait that long for something if nothing has."""
        newly = self._subscribe()
        with self._ready:
            if wait_s > 0:
                self._ready.wait_for(lambda: bool(self._events) or self._socket is None, wait_s)
            events, self._events = list(self._events), deque()
            dropped, self._dropped = self._dropped, 0
            connected = self._socket is not None
        return {
            "events": events,
            "dropped": dropped,
            "newly_subscribed": newly,
            "connected": connected,
        }

    def close(self) -> None:
        with self._ready:
            socket, self._socket = self._socket, None
            self._ready.notify_all()
        if socket is not None:
            socket.close()

    def _subscribe(self) -> bool:
        """Connect and authenticate if not already subscribed. True if it just did."""
        with self._connecting:
            if self._socket is not None:
                return False
            # BridgeClient applies the loopback and https rules before the token goes anywhere.
            base_url = BridgeClient().base_url
            token = read_token()
            settled = threading.Event()
            failures: list[Exception] = []
            threading.Thread(
                target=self._run, args=(base_url, token, settled, failures), daemon=True
            ).start()
            settled.wait()  # every step in the thread is bounded by _CONNECT_TIMEOUT_S
            if not failures:
                return True
            if isinstance(failures[0], BridgeError):
                raise failures[0]
            raise BridgeError(
                f"Cannot subscribe to events at {base_url}. Is TouchDesigner open with the "
                f"bridge loaded? ({type(failures[0]).__name__})"
            ) from failures[0]

    def _run(
        self, base_url: str, token: str, settled: threading.Event, failures: list[Exception]
    ) -> None:
        """One connection's whole life, on its own thread."""
        socket = None
        try:
            # proxy=None: never route the token through HTTP_PROXY/ALL_PROXY.
            with connect(
                _events_url(base_url), proxy=None, open_timeout=_CONNECT_TIMEOUT_S
            ) as socket:
                socket.send(json.dumps({"type": "auth", "token": token}))
                reply = json.loads(socket.recv(timeout=_CONNECT_TIMEOUT_S))
                if not isinstance(reply, dict):
                    raise ValueError("not an object")  # noqa: TRY004
                if reply.get("type") != "hello":
                    raise BridgeError(
                        "The bridge rejected the event subscription "
                        f"({reply.get('error', 'no reason given')}). Rebuild or reload the bridge."
                    )
                check_api_version(reply)
                with self._ready:
                    self._socket = socket
                settled.set()
                for message in socket:
                    self._take(message)
        except (OSError, WebSocketException, ValueError, BridgeError) as exc:
            if not settled.is_set():
                failures.append(exc)
        finally:
            with self._ready:
                if socket is not None and self._socket is socket:
                    self._socket = None
                self._ready.notify_all()
            settled.set()

    def _take(self, message: str | bytes) -> None:
        try:
            body = json.loads(message)
            if body["type"] != "events":
                return
            events = [e for e in body["events"] if isinstance(e, dict)]
            dropped = int(body.get("dropped", 0))
        except (ValueError, KeyError, TypeError):
            return  # not something this server understands
        with self._ready:
            self._events.extend(events)
            self._dropped += dropped
            while len(self._events) > MAX_BUFFERED:
                self._events.popleft()
                self._dropped += 1
            self._ready.notify_all()
