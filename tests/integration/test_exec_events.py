"""Live checks for td_exec_python and td_get_events: real stdio server -> bridge in TouchDesigner.

Opt-in (a plain `pytest` skips it). Needs the same setup as test_roundtrip.py: a bridge built
with `python3 bridge/build_spike.py --test-fixtures` loaded in TouchDesigner, and
TD_MCP_TOKEN_FILE set. It turns the exec toggle on through a test-only route and leaves it off.

The endless-loop cases give up on their own after 20 seconds, so a time limit that fails to
work fails the test instead of freezing TouchDesigner for good.
"""

import asyncio
import os
import sys
from collections.abc import Iterator
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

from td_mcp.client import BridgeClient

pytestmark = pytest.mark.integration

BOX = "/td_mcp_exec_test"
# A one-line loop with a way out: `time` is read through __import__ to keep it on one line.
ENDLESS = "t = __import__('time').time() + 20\nwhile __import__('time').time() < t: pass"


def session(steps):
    """Run `steps(call)` against one server process, so its event subscription persists."""

    async def run():
        transport = StdioTransport(
            command=sys.executable, args=["-m", "td_mcp.server"], env=dict(os.environ)
        )
        async with Client(transport) as client:

            async def call(tool: str, **args: Any) -> dict[str, Any]:
                result = await client.call_tool(tool, args, raise_on_error=False)
                if result.is_error:
                    return {"refused": str(getattr(result.content[0], "text", result.content[0]))}
                assert result.structured_content is not None
                return result.structured_content

            return await steps(call)

    return asyncio.run(run())


def tool(tool_name: str, **args: Any) -> dict[str, Any]:
    async def one(call):
        return await call(tool_name, **args)

    return session(one)


def gate(on: bool) -> None:
    assert BridgeClient().get("/set-exec-gate", {"on": int(on)})["result"]["on"] is on


@pytest.fixture(scope="module", autouse=True)
def box() -> Iterator[None]:
    if not os.environ.get("TD_MCP_TOKEN_FILE") and not os.environ.get("TD_MCP_TOKEN"):
        pytest.fail("Set TD_MCP_TOKEN_FILE (see this file's docstring). Not skipping on purpose.")
    tool("td_create_operator", parent="/", type="baseCOMP", name=BOX[1:])
    yield
    gate(False)
    tool("td_timeline", play=True)
    tool("td_delete_operator", path=BOX)


def test_exec_is_refused_while_the_toggle_is_off():
    gate(False)

    assert "turned off" in tool("td_exec_python", code="1")["refused"]


def test_printed_text_values_and_operator_types_work():
    gate(True)

    result = tool(
        "td_exec_python",
        code=f"made = op('{BOX}').create(noiseTOP, 'n')\nprint('made', made.name)\nmade.path",
    )

    assert result["ok"], result
    assert result["output"] == "made n\n"
    assert result["value"] == repr(f"{BOX}/n")
    assert result["undo_label"]


def test_a_successful_run_is_undone_by_td_undo():
    gate(True)
    tool("td_exec_python", code=f"op('{BOX}').create(noiseTOP, 'undo_me')")

    tool("td_undo")

    assert "refused" in tool("td_get_operator", path=f"{BOX}/undo_me")


def test_a_failing_run_is_rolled_back():
    gate(True)

    result = tool("td_exec_python", code=f"op('{BOX}').create(noiseTOP, 'half')\n1 / 0")

    assert result["ok"] is False and result["rolled_back"] is True, result
    assert result["failure"] == "ZeroDivisionError: division by zero at line 2"
    assert "refused" in tool("td_get_operator", path=f"{BOX}/half")


def test_a_one_line_endless_loop_is_stopped():
    gate(True)

    result = tool("td_exec_python", code=ENDLESS, timeout_s=2)

    assert result["failure"] == "stopped after the 2 second time limit", result


def test_user_edits_and_errors_arrive_as_events_even_with_the_timeline_paused():
    tool("td_timeline", play=False)

    async def steps(call):
        first = await call("td_get_events")
        assert first["newly_subscribed"] and first["connected"], first
        BridgeClient().get("/foreign-edit")
        edit = await call("td_get_events", wait_s=10)
        # A GLSL TOP whose shader does not compile raises an error or warning.
        await call("td_create_operator", parent=BOX, type="glslTOP", name="bad")
        gate(True)
        await call(
            "td_exec_python",
            code=f"d = op('{BOX}/bad').par.pixeldat.eval()\nd.text = 'not glsl'\n"
            f"op('{BOX}/bad').cook(force=True)",
        )
        problems = await call("td_get_events", wait_s=10)
        return edit, problems

    edit, problems = session(steps)

    assert {"type": "edit", "label": "Test Foreign Edit"} in edit["events"], edit
    assert any(
        e["type"] in ("error", "warning") and e["path"].startswith(f"{BOX}/bad")
        for e in problems["events"]
    ), problems
    assert not any(str(e.get("label", "")).startswith("td-mcp ") for e in problems["events"])
