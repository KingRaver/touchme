"""Visual regression: build known networks, capture them, compare with the images in tests/golden.

Opt-in (a plain `pytest` skips it). Needs a bridge loaded in TouchDesigner and TD_MCP_TOKEN_FILE
set. Everything is built inside /td_mcp_visual, which is deleted after each test. The changes
stay in TouchDesigner's undo history.

Only networks that render the same picture every time belong here: nothing driven by time, an
LFO, audio or feedback.

The golden images were rendered on the build in research/TD_ENVIRONMENT.md, on Apple silicon.
After a deliberate change, or on another GPU or build, record them again and look at each one:

  TD_MCP_UPDATE_GOLDEN=1 uv run pytest tests/integration/test_visual_regression.py \\
      -m integration

A run that records reports every scene as skipped, so it cannot pass for a comparison.
"""

import base64
import io
import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PIL import Image

from build_fixture import Net
from image_compare import difference
from td_harness import Td
from td_mcp.client import BridgeClient

pytestmark = pytest.mark.integration

GOLDEN = Path(__file__).resolve().parents[1] / "golden"
ROOT = "/td_mcp_visual"


def _generator(net: Net, box: str, type: str, name: str) -> str:
    made = net.make(box, type, name)
    net.set(made, outputresolution="custom", resolutionw=256, resolutionh=256)
    return made


def _then(net: Net, box: str, source: str, type: str, name: str) -> str:
    made = net.make(box, type, name)
    net.wire(source, made)
    return made


def ramp(net: Net, box: str) -> str:
    return _generator(net, box, "rampTOP", "ramp")


def noise(net: Net, box: str) -> str:
    return _generator(net, box, "noiseTOP", "noise")


def disc_over_background(net: Net, box: str) -> str:
    back = _generator(net, box, "constantTOP", "back")
    net.set(back, colorr=0.05, colorg=0.1, colorb=0.35)
    disc = _generator(net, box, "circleTOP", "disc")
    net.set(disc, fillcolorr=1, fillcolorg=0.55, fillcolorb=0.1, centerx=0.15)
    over = net.make(box, "compositeTOP", "over")
    net.wire(disc, over, 0)
    net.wire(back, over, 1)
    net.set(over, operand="over")
    return over


def blurred_inverted(net: Net, box: str) -> str:
    rectangle = _generator(net, box, "rectangleTOP", "rectangle")
    net.set(rectangle, bgalpha=1)
    blur = _then(net, box, rectangle, "blurTOP", "blur")
    net.set(blur, size=24)
    level = _then(net, box, blur, "levelTOP", "level")
    net.set(level, invert=1)
    return level


def rotated_edges(net: Net, box: str) -> str:
    rectangle = _generator(net, box, "rectangleTOP", "rectangle")
    net.set(rectangle, bgalpha=1)
    turn = _then(net, box, rectangle, "transformTOP", "turn")
    net.set(turn, rotate=30)
    return _then(net, box, turn, "edgeTOP", "edges")


def glsl_invert_recipe(net: Net, box: str) -> str:
    return net.client.apply_recipe(box, "glsl_invert_pass", None, None, None)["primary_output"]


SCENES: list[Callable[[Net, str], str]] = [
    ramp,
    noise,
    disc_over_background,
    blurred_inverted,
    rotated_edges,
    glsl_invert_recipe,
]


@pytest.fixture(scope="module")
def td() -> Td:
    if not os.environ.get("TD_MCP_TOKEN_FILE") and not os.environ.get("TD_MCP_TOKEN"):
        pytest.fail("Set TD_MCP_TOKEN_FILE (see this file's docstring). Not skipping on purpose.")
    return Td()


@pytest.fixture
def net() -> Iterator[Net]:
    built = Net(BridgeClient())
    if built.exists(ROOT):  # left behind by an interrupted run
        built.client.delete_operator(ROOT)
    built.make("/", "baseCOMP", ROOT.lstrip("/"))
    try:
        yield built
    finally:
        built.client.delete_operator(ROOT)


def capture(td: Td, path: str) -> bytes:
    """The PNG a model would get from td_capture_top."""
    content = td._call("td_capture_top", {"path": path}).content[0]
    return base64.b64decode(content.data)


def open_png(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


@pytest.mark.parametrize("scene", SCENES, ids=[scene.__name__ for scene in SCENES])
def test_scene_matches_its_golden_image(td, net, scene, tmp_path):
    rendered = capture(td, scene(net, ROOT))
    golden = GOLDEN / f"{scene.__name__}.png"
    if os.environ.get("TD_MCP_UPDATE_GOLDEN") == "1":
        GOLDEN.mkdir(exist_ok=True)
        golden.write_bytes(rendered)
        pytest.skip(f"recorded {golden}; look at it before committing")
    assert golden.is_file(), f"no golden image {golden}; see this file's docstring"
    problem = difference(open_png(rendered), Image.open(golden))
    if problem:
        actual = tmp_path / f"{scene.__name__}.actual.png"
        actual.write_bytes(rendered)
        pytest.fail(f"{scene.__name__}: {problem}. Rendered image: {actual}; golden: {golden}")


def test_a_small_change_to_a_network_is_caught(td, net):
    """Guards against a comparison loose enough to pass anything."""
    output = disc_over_background(net, ROOT)
    net.set(f"{ROOT}/disc", centerx=0.17)  # about 5 pixels
    golden = GOLDEN / "disc_over_background.png"
    assert difference(open_png(capture(td, output)), Image.open(golden)) is not None
