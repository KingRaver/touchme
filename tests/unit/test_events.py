"""The server's event subscription, against a real local WebSocket server."""

import json
import threading

import pytest
from websockets.sync.server import serve

from td_mcp.client import EXPECTED_API_VERSION
from td_mcp.errors import BridgeError
from td_mcp.events import EventStream


class Bridge:
    def __init__(self):
        self.connections: list = []
        self.hello = {"type": "hello", "api_version": EXPECTED_API_VERSION}
        self.server = serve(self._handle, "127.0.0.1", 0)
        self.port = self.server.socket.getsockname()[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def _handle(self, connection):
        auth = json.loads(connection.recv())
        if auth != {"type": "auth", "token": "tok"}:
            connection.send(json.dumps({"type": "error", "error": "missing or wrong token"}))
            return
        connection.send(json.dumps(self.hello))
        self.connections.append(connection)
        for _ in connection:
            pass

    def push(self, *events, dropped=0):
        self.connections[-1].send(json.dumps({"type": "events", "events": events, "dropped": dropped}))


@pytest.fixture
def fake(monkeypatch):
    bridge = Bridge()
    monkeypatch.setenv("TD_MCP_URL", f"http://127.0.0.1:{bridge.port}")
    monkeypatch.setenv("TD_MCP_TOKEN", "tok")
    yield bridge
    bridge.server.shutdown()


@pytest.fixture
def stream():
    stream = EventStream()
    yield stream
    stream.close()


EDIT = {"type": "edit", "label": "Move Nodes"}


def test_the_first_read_subscribes_and_later_reads_hand_over_what_arrived(fake, stream):
    first = stream.read()
    assert first == {"events": [], "dropped": 0, "newly_subscribed": True, "connected": True}

    fake.push(EDIT, dropped=3)
    second = stream.read(wait_s=5)

    assert second == {"events": [EDIT], "dropped": 3, "newly_subscribed": False, "connected": True}
    assert stream.read()["events"] == []


def test_a_dropped_connection_is_reported_and_reopened(fake, stream):
    stream.read()
    threading.Timer(0.3, fake.connections[-1].close).start()
    assert stream.read(wait_s=5)["connected"] is False

    assert stream.read()["newly_subscribed"] is True
    assert len(fake.connections) == 2


def test_the_buffer_is_bounded(fake, stream):
    stream.read()
    for _ in range(11):
        fake.push(*[EDIT] * 50)
    fake.push({"type": "edit", "label": "last"})
    while not any(e["label"] == "last" for e in stream._events):
        with stream._ready:
            stream._ready.wait(1)

    batch = stream.read()

    assert len(batch["events"]) == 500 and batch["dropped"] == 51


def test_a_wrong_token_is_an_error(fake, stream, monkeypatch):
    monkeypatch.setenv("TD_MCP_TOKEN", "other")

    with pytest.raises(BridgeError, match="rejected the event subscription"):
        stream.read()


def test_an_old_bridge_is_refused(fake, stream):
    fake.hello = {"type": "hello", "api_version": "0.6.0"}

    with pytest.raises(BridgeError, match="Rebuild"):
        stream.read()


def test_no_bridge_is_an_error(stream, monkeypatch):
    monkeypatch.setenv("TD_MCP_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("TD_MCP_TOKEN", "tok")

    with pytest.raises(BridgeError, match="Cannot subscribe"):
        stream.read()


def test_a_non_loopback_url_never_gets_the_token(stream, monkeypatch):
    monkeypatch.setenv("TD_MCP_URL", "http://example.com:9991")
    monkeypatch.setenv("TD_MCP_TOKEN", "tok")

    with pytest.raises(BridgeError, match="Refusing"):
        stream.read()
