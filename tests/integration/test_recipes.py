"""Live recipe/palette checks: real stdio server -> bridge in TouchDesigner.

Opt-in (a plain `pytest` skips it). Needs the same setup as test_roundtrip.py: a bridge built
from the current bridge/src/ sources (bridge API 0.6.0) loaded in TouchDesigner, and
TD_MCP_TOKEN_FILE set.

Everything happens inside one new COMP at the project root, which is deleted at the end. The
changes stay in TouchDesigner's undo history.
"""

import asyncio
import base64
import io
import os
import sys
import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from PIL import Image, ImageChops, ImageStat

from td_mcp.client import BridgeClient

pytestmark = pytest.mark.integration


class Td:
    """Calls tools on a real stdio server, one process per call."""

    def _call(self, tool: str, args: dict[str, Any]) -> Any:
        async def run():
            transport = StdioTransport(
                command=sys.executable, args=["-m", "td_mcp.server"], env=dict(os.environ)
            )
            async with Client(transport) as client:
                return await client.call_tool(tool, args, raise_on_error=False)

        result = asyncio.run(run())
        if result.is_error:
            raise Refused(str(getattr(result.content[0], "text", result.content[0])))
        return result

    def __call__(self, tool: str, **args: Any) -> dict[str, Any]:
        result = self._call(tool, args)
        assert result.structured_content is not None
        return result.structured_content

    def image(self, path: str) -> Image.Image:
        content = self._call("td_capture_top", {"path": path}).content[0]
        return Image.open(io.BytesIO(base64.b64decode(content.data))).convert("RGB")

    def par(self, path: str, name: str) -> dict[str, Any]:
        (found,) = self("td_get_parameters", path=path, name=name)["parameters"]
        return found

    def refused(self, tool: str, **args: Any) -> str:
        with pytest.raises(Refused) as caught:
            self(tool, **args)
        return str(caught.value)

    def exists(self, path: str) -> bool:
        try:
            self("td_get_operator", path=path)
        except Refused:
            return False
        return True


class Refused(Exception):
    pass


@pytest.fixture(scope="module")
def td() -> Td:
    if not os.environ.get("TD_MCP_TOKEN_FILE") and not os.environ.get("TD_MCP_TOKEN"):
        pytest.fail("Set TD_MCP_TOKEN_FILE (see this file's docstring). Not skipping on purpose.")
    return Td()


@pytest.fixture
def box(td: Td) -> Iterator[str]:
    made = td("td_create_operator", parent="/", type="baseCOMP", name="td_mcp_test")
    yield made["path"]
    if td.exists(made["path"]):
        td("td_delete_operator", path=made["path"])


# --- td_apply_recipe ------------------------------------------------------------------------


def lit(img: Image.Image) -> int:
    """Pixels clearly brighter than black."""
    return sum(img.convert("L").histogram()[24:])


def samples(path: str, name: str, count: int = 14) -> list[float]:
    """A parameter's value over a few seconds. Direct client calls, to sample quickly."""
    values = []
    for _ in range(count):
        (found,) = BridgeClient().get_parameters(path, name)["parameters"]
        values.append(float(found["value"]))
        time.sleep(0.37)
    return values


def test_feedback_loop_leaves_a_trail(td, box):
    result = td("td_apply_recipe", parent=box, recipe="feedback_loop")
    trail = td.image(result["primary_output"])
    for _ in range(8):  # each capture cooks the loop, so the trail builds up
        time.sleep(0.1)
        trail = td.image(result["primary_output"])
    source = td.image(result["nodes"]["source"])
    assert lit(source) > 0
    assert lit(trail) > 2 * lit(source)
    assert td("td_get_errors", path=box)["status"] == "clean"


def test_glsl_invert_pass_inverts_its_source(td, box):
    result = td("td_apply_recipe", parent=box, recipe="glsl_invert_pass")
    assert result["nodes"]["shader"].endswith("_pixel")  # reused the docked DAT, not a new one
    source = td.image(result["nodes"]["source"])  # the default Noise TOP holds still
    output = td.image(result["primary_output"])
    difference = ImageChops.difference(ImageChops.invert(source), output)
    assert max(ImageStat.Stat(difference).mean) < 1
    assert td("td_get_errors", path=box)["status"] == "clean"


def test_audio_reactive_chain_follows_the_sample_audio(td, box):
    result = td("td_apply_recipe", parent=box, recipe="audio_reactive_chain")
    assert td.par(result["nodes"]["visual"], "amp")["mode"] == "ParMode.EXPRESSION"
    values = samples(result["nodes"]["visual"], "amp")
    assert max(values) > 0.05
    assert max(values) - min(values) > 0.02
    assert td("td_get_errors", path=box)["status"] == "clean"


def test_projector_output_window_links_by_parameter_not_a_wire(td, box):
    result = td("td_apply_recipe", parent=box, recipe="projector_output_window", options={"display": 1})
    window = td("td_get_operator", path=result["nodes"]["window"])
    assert window["inputs"] == []
    assert td.par(result["nodes"]["window"], "winop")["value"] == result["nodes"]["source"]
    assert td.par(result["nodes"]["window"], "display")["value"] == 1


def test_installation_trigger_response_flashes_and_fades(td, box):
    result = td("td_apply_recipe", parent=box, recipe="installation_trigger_response")
    assert td.par(result["nodes"]["response"], "opacity")["mode"] == "ParMode.EXPRESSION"
    # Brightness of the rendered image: reading the parameter alone does not cook the TOP.
    values = []
    for _ in range(14):
        values.append(ImageStat.Stat(td.image(result["primary_output"])).mean[0])
        time.sleep(0.1)
    assert max(values) > 50
    assert min(values) < 10
    assert td("td_get_errors", path=box)["status"] == "clean"


def test_recipe_is_one_undo_step(td, box):
    result = td("td_apply_recipe", parent=box, recipe="feedback_loop")
    assert result["undo_label"] is not None
    td("td_undo")
    assert not td.exists(result["nodes"]["composite"])


def test_unknown_recipe_is_refused_with_the_available_list(td, box):
    message = td.refused("td_apply_recipe", parent=box, recipe="not_a_real_recipe")
    assert "feedback_loop" in message


# --- td_instantiate_palette ------------------------------------------------------------------


def test_instantiate_palette_loads_a_known_builtin_component(td, box):
    result = td("td_instantiate_palette", parent=box, name="search", category="Tools")
    assert result["source"] == "builtin" and result["category"] == "Tools"
    assert td.exists(result["path"])


def test_instantiate_palette_unknown_name_is_refused_with_a_suggestion(td, box):
    message = td.refused("td_instantiate_palette", parent=box, name="popmenu")
    assert "popMenu" in message


def test_instantiate_palette_ambiguous_name_lists_categories(td, box):
    # Known live duplicate across categories (research for Phase 5): UI/operatorPath.tox and
    # UI/Basic Widgets/operatorPath.tox.
    message = td.refused("td_instantiate_palette", parent=box, name="operatorPath")
    assert "UI" in message and "category" in message


def test_instantiate_palette_is_one_undo_step(td, box):
    result = td("td_instantiate_palette", parent=box, name="search", category="Tools")
    td("td_undo")
    assert not td.exists(result["path"])
    td("td_redo")
    assert td.exists(result["path"])


def test_instantiate_palette_rename_changes_the_path(td, box):
    result = td("td_instantiate_palette", parent=box, name="search", category="Tools", rename="finder")
    assert result["path"] == f"{box}/finder" and result["renamed"] is False
    assert td.exists(result["path"])
