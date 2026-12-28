"""Derive every answer in evals/td_eval.xml from the live fixture, with read-only tools only.

Opt-in (a plain `pytest` skips it). Needs a bridge loaded in TouchDesigner and TD_MCP_TOKEN_FILE
set. Builds /td_eval, replacing one left behind, and deletes it at the end. The changes stay in
TouchDesigner's undo history.

This checks that each question can be answered with the tools and that the stored answer is
right. It does not measure how often a model gets there.
"""

import os
import re
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest

from build_fixture import ROOT, build, remove
from td_harness import Td
from td_mcp.client import BridgeClient

pytestmark = pytest.mark.integration

EVAL_FILE = Path(__file__).resolve().parents[2] / "evals" / "td_eval.xml"
ANSWERS = [(pair.findtext("answer") or "") for pair in ET.parse(EVAL_FILE).getroot()]


def name_of(path: str) -> str:
    return path.rsplit("/", 1)[-1]


def number(value: float) -> str:
    return f"{round(value, 3):g}"


def only(found: list[str]) -> str:
    assert len(found) == 1, f"expected one candidate, got {found}"
    return found[0]


def parameter(td: Td, path: str, name: str) -> dict:
    (found,) = td("td_get_parameters", path=path, name=name)["parameters"]
    return found


def odd_tile(td: Td) -> str:
    children = td("td_list_children", path=f"{ROOT}/tiles", family="TOP")["children"]
    assert len(children) == 12
    sizes = {child["path"]: td.image(child["path"]).size for child in children}
    usual = Counter(sizes.values()).most_common(1)[0][0]
    return only([name_of(path) for path, size in sizes.items() if size != usual])


def routed_source(td: Td) -> str:
    path = f"{ROOT}/routing/out1"
    for _ in range(10):
        op = td("td_get_operator", path=path)
        if not op["inputs"]:
            return name_of(path)
        index = 0
        if op["type"] == "switch":
            index = int(parameter(td, path, "index")["value"])
        path = op["inputs"][index]
    raise AssertionError("no source found")


def red_on_blue(td: Td) -> str:
    children = td("td_list_children", path=f"{ROOT}/looks", family="TOP")["children"]
    found = []
    for child in children:
        if name_of(child["path"]).startswith("final"):
            image = td.image(child["path"])
            centre = image.getpixel((image.width // 2, image.height // 2))
            corner = image.getpixel((2, 2))
            if centre == (255, 0, 0) and corner == (0, 0, 255):
                found.append(name_of(child["path"]))
    return only(found)


def missing_operator(td: Td) -> str:
    report = td("td_get_errors", path=f"{ROOT}/broken")
    rows = report["errors"] + report["warnings"]
    assert len(rows) >= 2  # the missing path is not the only problem to read past
    named = [re.search(r'Invalid path for node "([^"]+)"', row["message"]) for row in rows]
    return only(sorted({name_of(match.group(1)) for match in named if match}))


def hand_entered_number(td: Td) -> str:
    size = parameter(td, f"{ROOT}/control/soften", "size")
    referenced = only(re.findall(r"op\('([^']+)'\)", size["expr"]))
    path = f"{ROOT}/control/{referenced}"
    for _ in range(10):
        inputs = td("td_get_operator", path=path)["inputs"]
        if not inputs:
            break
        path = only(inputs)
    return number(parameter(td, path, "const0value")["value"])


def humidity_peak(td: Td) -> str:
    values: list[float] = []
    start: int | None = 0
    while start is not None:
        page = td(
            "td_read_chop", path=f"{ROOT}/data/sensor", channels="humidity", start=start, count=2000
        )
        values += page["channels"][0]["values"]
        start = page["next_offset"]
    assert values.count(max(values)) == 1
    return str(values.index(max(values)))


def longest_atrium_cue(td: Td) -> str:
    rows: list[list[str]] = []
    offset: int | None = 0
    pages = 0
    while offset is not None:
        page = td("td_read_dat", path=f"{ROOT}/data/cues", row_offset=offset, row_limit=500)
        rows += page["rows"]
        offset = page["next_row_offset"]
        pages += 1
    assert pages > 1
    atrium = [(int(seconds), cue) for cue, zone, seconds in rows[1:] if zone == "atrium"]
    longest = max(atrium)[0]
    return only([cue for seconds, cue in atrium if seconds == longest])


def output_width(td: Td) -> str:
    return number(td("td_read_sop_info", path=f"{ROOT}/geometry/out1")["size"][0])


def chop_only_noise_type(td: Td) -> str:
    menus = {}
    for kind in ("noiseCHOP", "noiseTOP"):
        (found,) = td("td_describe_operator_type", type=kind, name="type")["parameters"]
        menus[kind] = set(found["menu_names"])
    return only(sorted(menus["noiseCHOP"] - menus["noiseTOP"]))


def output_function(td: Td) -> str:
    results = td("td_search_docs", query="GLSL TOP pixel shader output color", limit=20)["results"]
    text = "\n".join(passage["text"] for passage in results)
    return only(sorted(set(re.findall(r"fragColor\s*=\s*(\w+)\(", text))))


DERIVATIONS: list[Callable[[Td], str]] = [
    odd_tile,
    routed_source,
    red_on_blue,
    missing_operator,
    hand_entered_number,
    humidity_peak,
    longest_atrium_cue,
    output_width,
    chop_only_noise_type,
    output_function,
]


@pytest.fixture(scope="module")
def td():
    if not os.environ.get("TD_MCP_TOKEN_FILE") and not os.environ.get("TD_MCP_TOKEN"):
        pytest.fail("Set TD_MCP_TOKEN_FILE (see this file's docstring). Not skipping on purpose.")
    client = BridgeClient()
    build(client, replace=True)
    try:
        yield Td(read_only=True)
    finally:
        remove(client)


def test_there_is_one_derivation_for_each_question():
    assert len(DERIVATIONS) == len(ANSWERS)


@pytest.mark.parametrize(
    ("derive", "answer"), list(zip(DERIVATIONS, ANSWERS)), ids=[d.__name__ for d in DERIVATIONS]
)
def test_answer(td, derive, answer):
    assert derive(td) == answer
