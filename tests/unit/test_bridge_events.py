"""The bridge's WebSocket subscription and the events it sends, against the fakes in
test_bridge_changes.py. Live behavior is covered by tests/integration/test_exec_events.py."""

import json

import pytest
from test_bridge_changes import BRIDGE, TOKEN, Bridge


class Socket:
    """The Web Server DAT's WebSocket methods."""

    path = BRIDGE + "/ws"

    def __init__(self):
        self.sent: list = []
        self.closed: list = []
        self.webSocketConnections = ["a", "b"]

    def webSocketSendText(self, client, data):
        self.sent.append((client, json.loads(data)))

    def webSocketClose(self, client):
        self.closed.append(client)


@pytest.fixture
def bridge(tmp_path):
    return Bridge(tmp_path / "logs" / "audit.jsonl")


@pytest.fixture
def socket():
    return Socket()


def say(bridge, socket, client, message):
    bridge.module()["onWebSocketReceiveText"](socket, client, json.dumps(message))


def subscribe(bridge, socket, client="a"):
    say(bridge, socket, client, {"type": "auth", "token": TOKEN})


def poll(bridge, socket):
    """One check; returns the events sent by it."""
    before = len(socket.sent)
    bridge.module()["poll_events"](socket)
    return [event for _client, message in socket.sent[before:] for event in message["events"]]


def user_edit(bridge, label):
    bridge.undo.startBlock(label)
    bridge.undo.endBlock()


def test_the_right_token_subscribes(bridge, socket):
    subscribe(bridge, socket)

    assert socket.sent == [("a", {"type": "hello", "api_version": "0.7.0"})]
    assert socket.closed == []


@pytest.mark.parametrize(
    "message",
    [{"type": "auth", "token": "wrong"}, {"type": "hi", "token": TOKEN}, {}, [], "text", None],
)
def test_anything_else_is_closed_and_gets_no_events(bridge, socket, message):
    say(bridge, socket, "a", message)
    user_edit(bridge, "Move Nodes")

    assert socket.closed == ["a"]
    assert poll(bridge, socket) == []
    assert [m["type"] for _c, m in socket.sent] == ["error"]


def test_a_users_edit_and_undo_are_sent_and_our_own_are_not(bridge, socket):
    subscribe(bridge, socket)

    user_edit(bridge, "Move Nodes")
    user_edit(bridge, "td-mcp 12ab: create")
    assert poll(bridge, socket) == [{"type": "edit", "label": "Move Nodes"}]

    bridge.undo.undo()  # ours
    bridge.undo.undo()  # the user's
    assert poll(bridge, socket) == [{"type": "undone", "label": "Move Nodes"}]


def test_a_repeated_label_counts_as_a_new_edit(bridge, socket):
    user_edit(bridge, "Move Nodes")
    subscribe(bridge, socket)

    user_edit(bridge, "Move Nodes")

    assert poll(bridge, socket) == [{"type": "edit", "label": "Move Nodes"}]
    assert poll(bridge, socket) == []


def test_errors_are_sent_when_they_appear_and_when_they_clear(bridge, socket):
    project = bridge.world.ops["/project1"]
    project.warning_text = "/project1/old:Warning: already there"
    subscribe(bridge, socket)

    project.error_text = "/project1/glsl1:  Error: compile failed"
    assert poll(bridge, socket) == [
        {"type": "error", "path": "/project1/glsl1", "message": "compile failed"}
    ]

    project.error_text = ""
    assert poll(bridge, socket) == [
        {"type": "error_cleared", "path": "/project1/glsl1", "message": "compile failed"}
    ]


def test_an_unreadable_stream_does_not_report_its_rows_cleared(bridge, socket):
    project = bridge.world.ops["/project1"]
    project.error_text = "/project1/n:  Error: broken"
    subscribe(bridge, socket)

    project.error_text = None

    def fail(recurse=False):
        raise RuntimeError("cannot read")

    project.errors = fail
    assert poll(bridge, socket) == []


def test_ui_sys_and_the_bridge_itself_are_left_out(bridge, socket):
    subscribe(bridge, socket)
    for path in ("/ui", "/sys"):
        bridge.world.ops[path].error_text = path + "/x:  Error: theirs"
    bridge.world.ops["/project1"].error_text = BRIDGE + "/cb:  Error: ours"

    assert poll(bridge, socket) == []


def test_checks_are_scheduled_on_a_clock_that_runs_while_the_timeline_is_paused(bridge, socket):
    assert bridge.scheduled == []

    subscribe(bridge, socket)

    ((script, path, _chain), options), = bridge.scheduled
    assert "module.tick" in script and path == socket.path
    assert options == {"delayMilliSeconds": 1000, "delayRef": "independent clock"}


def tick(bridge, socket, chain):
    bridge.module()["tick"](socket, chain)


def test_each_check_sends_what_changed_and_schedules_the_next(bridge, socket):
    subscribe(bridge, socket)
    user_edit(bridge, "Move Nodes")

    tick(bridge, socket, bridge.scheduled[-1][0][2])

    assert socket.sent[-1][1]["events"] == [{"type": "edit", "label": "Move Nodes"}]
    assert len(bridge.scheduled) == 2


def test_an_older_chain_and_one_with_nobody_listening_end(bridge, socket):
    subscribe(bridge, socket, "a")
    older = bridge.scheduled[-1][0][2]
    subscribe(bridge, socket, "b")
    newer = bridge.scheduled[-1][0][2]

    tick(bridge, socket, older)
    assert len(bridge.scheduled) == 2

    for client in ("a", "b"):
        bridge.module()["onWebSocketClose"](socket, client)
    tick(bridge, socket, newer)
    assert len(bridge.scheduled) == 2


def test_a_check_that_fails_still_schedules_the_next(bridge, socket):
    subscribe(bridge, socket)
    user_edit(bridge, "Move Nodes")
    socket.webSocketConnections = 5  # not a list: `in` raises

    tick(bridge, socket, bridge.scheduled[-1][0][2])

    assert len(bridge.scheduled) == 2


def test_gone_clients_are_dropped(bridge, socket):
    subscribe(bridge, socket, "a")
    subscribe(bridge, socket, "b")
    socket.webSocketConnections = ["b"]
    user_edit(bridge, "Move Nodes")
    before = len(socket.sent)

    poll(bridge, socket)

    assert [client for client, _m in socket.sent[before:]] == ["b"]
    bridge.module()["onWebSocketClose"](socket, "b")
    assert bridge.world.ops[BRIDGE].storage.get("td_mcp_event_state") is None


def test_a_flood_is_cut_and_counted(bridge, socket):
    subscribe(bridge, socket)
    bridge.world.ops["/project1"].error_text = "\n".join(
        f"/project1/n{i}:  Error: broken" for i in range(60)
    )

    assert len(poll(bridge, socket)) == 50
    assert socket.sent[-1][1]["dropped"] == 10
