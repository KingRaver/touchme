"""The bridge's /exec route: its gate, audit line, time limit, output and rollback.

Uses the fakes in test_bridge_changes.py. Live behavior is covered by
tests/integration/test_exec_events.py.
"""

import sys

import pytest
from test_bridge_changes import BRIDGE, TOKEN, Bridge

GATE = "Allowexec"


@pytest.fixture
def bridge(tmp_path):
    return Bridge(tmp_path / "logs" / "audit.jsonl")


def allow(bridge):
    bridge.module()["_exec_gate"]().val = True


def run(bridge, code, **body):
    return bridge.change("/exec", code=code, **body)


def test_exec_is_off_until_the_toggle_is_on(bridge):
    result = run(bridge, "op('/project1').nodeX = 500")

    assert "turned off" in result["error"]
    assert bridge.world.ops["/project1"].nodeX == 0
    assert bridge.undo.undoStack == []
    assert bridge.audit()[-1]["event"] == "refused"


def test_ping_creates_the_toggle_switched_off(bridge):
    bridge.request("/ping", method="GET")

    assert bridge.world.ops[BRIDGE].par[GATE].val is False


def test_server_start_switches_the_toggle_off_again(bridge):
    allow(bridge)

    bridge.module()["onServerStart"](None)

    assert bridge.world.ops[BRIDGE].par[GATE].val is False


def test_printed_text_and_the_last_expression_come_back(bridge):
    allow(bridge)

    result = run(bridge, "print('hello')\nx = 6\nx * 7")

    assert (result["ok"], result["output"], result["value"]) == (True, "hello\n", "42")
    assert result["failure"] is None and result["rolled_back"] is None
    assert result["undo_label"] == bridge.undo.undoStack[0]


def test_the_whole_code_is_audited_before_and_the_outcome_after(bridge):
    allow(bridge)
    code = "value = '" + "a" * 5000 + "'"

    run(bridge, code)

    started, finished = bridge.audit()[-2:]
    assert (started["event"], started["code"]) == ("started", code)
    assert finished["event"] == "ok"


def test_nothing_runs_if_the_audit_log_cannot_be_written(bridge):
    allow(bridge)
    bridge.audit_path.parent.parent.joinpath("logs").write_text("a file, not a folder")

    result = run(bridge, "op('/project1').nodeX = 500")

    assert "audit log" in result["error"]
    assert bridge.world.ops["/project1"].nodeX == 0


def test_an_exception_is_reported_and_changes_are_rolled_back(bridge):
    allow(bridge)

    result = run(bridge, "print('before')\nop('/project1').nodeX = 500\nraise KeyError('nope')")

    assert result["ok"] is False and result["rolled_back"] is True
    assert result["failure"] == "KeyError: 'nope' at line 3"
    assert result["output"] == "before\n"
    assert bridge.world.ops["/project1"].nodeX == 0
    assert bridge.audit()[-1]["event"] == "failed"


@pytest.mark.parametrize(
    "code",
    [
        "while True: pass",  # no line events: needs instruction tracing
        "while 1: continue",
        "def f():\n    while True: pass\nf()",
        "class C:\n    while True: pass",
        "while True:\n    pass",
        "for _ in iter(int, 1): pass",
    ],
)
def test_an_endless_loop_is_stopped_and_the_trace_function_restored(bridge, code):
    allow(bridge)
    tracing = sys.gettrace()

    result = run(bridge, code, timeout_s=1)

    assert result["failure"] == "stopped after the 1 second time limit"
    assert sys.gettrace() is tracing


def test_except_exception_in_the_code_does_not_swallow_the_time_limit(bridge):
    allow(bridge)
    code = "try:\n    while True:\n        pass\nexcept Exception:\n    pass"

    result = run(bridge, code, timeout_s=1)

    assert "time limit" in result["failure"]


def test_system_exit_does_not_escape_the_callback(bridge):
    allow(bridge)

    result = run(bridge, "raise SystemExit(3)")

    assert result["failure"].startswith("SystemExit: 3")


def test_code_that_does_not_compile_is_refused_before_anything(bridge):
    allow(bridge)

    result = run(bridge, "def (")

    assert "does not compile" in result["error"]
    assert bridge.undo.undoStack == []


def test_limits_on_code_and_time(bridge):
    allow(bridge)

    assert "over" in run(bridge, "#" * 20001)["error"]
    assert "timeout_s" in run(bridge, "1", timeout_s=31)["error"]
    assert "timeout_s" in run(bridge, "1", timeout_s=0)["error"]


def test_the_token_is_not_among_the_names_and_is_redacted_from_replies(bridge):
    allow(bridge)

    result = run(bridge, f"print('TOKEN' in globals(), {TOKEN!r})\n{TOKEN!r}")

    assert result["output"] == "False <redacted>\n"
    assert TOKEN not in result["value"]


def test_long_output_is_cut_and_marked(bridge):
    allow(bridge)

    result = run(bridge, "print('a' * 30000)")

    assert len(result["output"]) == 20000 and result["output_truncated"] is True


def test_a_normal_build_has_no_route_that_turns_exec_on(bridge):
    status, _reply = bridge.request("/set-exec-gate", method="GET")

    assert status == 404
