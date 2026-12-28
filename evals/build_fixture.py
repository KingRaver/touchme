"""Build the network the questions in td_eval.xml ask about, inside /td_eval.

Needs the bridge loaded in TouchDesigner and TD_MCP_TOKEN_FILE set. Use a throwaway project.

Usage:
  uv run python evals/build_fixture.py             # build /td_eval (refuses if it exists)
  uv run python evals/build_fixture.py --replace   # delete /td_eval first, then build
  uv run python evals/build_fixture.py --remove    # delete /td_eval

The network is deterministic: the same build of TouchDesigner gives the same answers. Table data
is generated here, loaded through a temporary file that is removed at once, and stays in the DAT.
"""

import argparse
import os
import tempfile
from typing import Any

from td_mcp.client import BridgeClient
from td_mcp.errors import BridgeError

ROOT = "/td_eval"

ZONES = ["atrium", "gallery", "stair", "roof"]
CUE_ROWS = 700
SENSOR_ROWS = 2500


class Net:
    """Short forms of the construction calls, for building known networks."""

    def __init__(self, client: BridgeClient) -> None:
        self.client = client

    def make(self, parent: str, type: str, name: str) -> str:
        made = self.client.create_operator(parent, type, name, None, None)
        if made["renamed"]:
            raise RuntimeError(f"{parent}/{name} was taken; TouchDesigner made {made['path']}")
        return made["path"]

    def set(self, path: str, **values: Any) -> None:
        self.client.set_parameters(path, [{"name": k, "value": v} for k, v in values.items()])

    def expr(self, path: str, name: str, expression: str) -> None:
        self.client.set_parameters(path, [{"name": name, "expr": expression}])

    def wire(self, source: str, target: str, target_input: int = 0) -> None:
        self.client.connect(source, target, 0, target_input)

    def cook(self, path: str) -> None:
        """Render a TOP. An operator nothing looks at has not cooked, so reports no errors."""
        self.client.capture_top(path, "png")

    def exists(self, path: str) -> bool:
        try:
            self.client.get_operator(path)
        except BridgeError as error:
            if str(error).startswith("no operator at"):
                return False
            raise
        return True

    def table(self, parent: str, name: str, rows: list[list[str]]) -> str:
        """A table DAT holding `rows`. No tool writes DAT contents, so load them from a file."""
        dat = self.make(parent, "tableDAT", name)
        with tempfile.TemporaryDirectory(prefix="td-mcp-eval-") as folder:
            file = os.path.join(folder, f"{name}.tsv")
            with open(file, "w", encoding="utf-8") as handle:
                handle.writelines("\t".join(row) + "\n" for row in rows)
            self.set(dat, file=file)
            self.set(dat, syncfile=True)
            self.client.read_dat(dat, 0, 1)  # reading cooks the DAT, which is what loads the file
            self.set(dat, syncfile=False)  # so nothing is ever written back
            self.set(dat, file="")
        loaded = self.client.read_dat(dat, 0, 1)["num_rows"]
        if loaded != len(rows):
            raise RuntimeError(f"{dat} holds {loaded} rows, expected {len(rows)}")
        return dat


def cue_rows() -> list[list[str]]:
    rows = [["cue_id", "zone", "seconds"]]
    for i in range(1, CUE_ROWS + 1):
        rows.append([f"C{i:04d}", ZONES[(i * 7) % len(ZONES)], str(20 + (i * 37) % 211)])
    # The longest atrium cue is past the first page of 500, and a longer cue sits in another zone.
    rows[612] = ["C0612", "atrium", "412"]
    rows[140] = ["C0140", "roof", "587"]
    return rows


def sensor_rows() -> list[list[str]]:
    rows = [["temperature", "humidity", "pressure"]]
    for i in range(SENSOR_ROWS):
        temperature = 18 + ((i * 13) % 97) / 10
        humidity = 40 + ((i * 37) % 101) / 10
        if i == 2213:  # past the largest page of 2000
            humidity = 93.5
        if i == 611:  # a taller spike in another channel
            temperature = 96.0
        rows.append([f"{temperature:g}", f"{humidity:g}", str(1000 + (i * 7) % 53)])
    return rows


def _tiles(net: Net, root: str) -> None:
    comp = net.make(root, "baseCOMP", "tiles")
    for i in range(1, 13):
        tile = net.make(comp, "constantTOP", f"tile_{i:02d}")
        net.set(tile, colorr=(i % 3) / 2, colorg=(i % 4) / 3, colorb=(i % 5) / 4)
        if i == 2:  # custom, but the same size as the rest
            net.set(tile, outputresolution="custom", resolutionw=256, resolutionh=256)
        if i == 9:  # the odd one
            net.set(tile, outputresolution="custom", resolutionw=256, resolutionh=144)
        net.cook(tile)
    net.client.layout(comp)


def _routing(net: Net, root: str) -> None:
    comp = net.make(root, "baseCOMP", "routing")
    colors = {
        "src_ocean": (0.0, 0.3, 0.8),
        "src_ember": (0.9, 0.35, 0.05),
        "src_fern": (0.1, 0.6, 0.2),
        "src_slate": (0.35, 0.4, 0.45),
    }
    source = {}
    for name, (r, g, b) in colors.items():
        source[name] = net.make(comp, "constantTOP", name)
        net.set(source[name], colorr=r, colorg=g, colorb=b)
    selector = net.make(comp, "constantCHOP", "selector")
    net.set(selector, const0name="choice", const0value=1)

    switch_a = net.make(comp, "switchTOP", "switch_a")
    for index, name in enumerate(["src_ocean", "src_ember", "src_fern"]):
        net.wire(source[name], switch_a, index)
    net.set(switch_a, index=1)
    switch_b = net.make(comp, "switchTOP", "switch_b")
    for index, name in enumerate(["src_slate", "src_fern"]):
        net.wire(source[name], switch_b, index)
    final = net.make(comp, "switchTOP", "switch_final")
    net.wire(switch_b, final, 0)
    net.wire(switch_a, final, 1)
    net.expr(final, "index", "op('selector')['choice']")
    out = net.make(comp, "nullTOP", "out1")
    net.wire(final, out)
    net.cook(out)
    net.client.layout(comp)


def _looks(net: Net, root: str) -> None:
    comp = net.make(root, "baseCOMP", "looks")
    # (disc colour, background colour, inverted afterwards). The second reads as cyan on yellow
    # in its parameters and renders red on blue.
    looks = [
        ((1, 0, 0), (0, 0, 0), 0),
        ((0, 1, 1), (1, 1, 0), 1),
        ((0, 0, 1), (1, 0, 0), 0),
    ]
    for number, (disc, back, invert) in enumerate(looks, start=1):
        circle = net.make(comp, "circleTOP", f"shape_{number}")
        net.set(
            circle,
            fillcolorr=disc[0], fillcolorg=disc[1], fillcolorb=disc[2],
            bgcolorr=back[0], bgcolorg=back[1], bgcolorb=back[2], bgalpha=1,
        )  # fmt: skip
        level = net.make(comp, "levelTOP", f"grade_{number}")
        net.wire(circle, level)
        net.set(level, invert=invert)
        final = net.make(comp, "nullTOP", f"final_{number}")
        net.wire(level, final)
        net.cook(final)
    net.client.layout(comp)


def _broken(net: Net, root: str) -> None:
    comp = net.make(root, "baseCOMP", "broken")
    incoming = net.make(comp, "selectTOP", "incoming")
    net.set(incoming, top="camera_feed")  # no such operator
    grade = net.make(comp, "levelTOP", "grade")
    net.wire(incoming, grade)
    out = net.make(comp, "nullTOP", "out1")
    net.wire(grade, out)
    spare = net.make(comp, "compositeTOP", "spare_mix")  # reports a problem of another kind
    for path in (out, spare):
        net.cook(path)
    net.client.layout(comp)


def _control(net: Net, root: str) -> None:
    comp = net.make(root, "baseCOMP", "control")
    dial = net.make(comp, "constantCHOP", "dial")
    net.set(dial, const0name="amount", const0value=6)
    old = net.make(comp, "constantCHOP", "dial_old")  # not connected to anything
    net.set(old, const0name="amount", const0value=11)
    scale = net.make(comp, "mathCHOP", "scale")
    net.wire(dial, scale)
    net.set(scale, gain=3, postoff=2)
    noise = net.make(comp, "noiseTOP", "plate")
    soften = net.make(comp, "blurTOP", "soften")
    net.wire(noise, soften)
    net.expr(soften, "size", "op('scale')['amount']")
    net.cook(soften)
    net.client.layout(comp)


def _data(net: Net, root: str) -> None:
    comp = net.make(root, "baseCOMP", "data")
    net.table(comp, "cues", cue_rows())
    samples = net.table(comp, "sensor_table", sensor_rows())
    sensor = net.make(comp, "dattoCHOP", "sensor")
    net.set(sensor, dat=samples, firstrow="names", firstcolumn="values", output="chanpercol")
    net.client.layout(comp)


def _geometry(net: Net, root: str) -> None:
    comp = net.make(root, "baseCOMP", "geometry")
    floor = net.make(comp, "gridSOP", "floor")
    net.set(floor, sizex=9)
    box = net.make(comp, "boxSOP", "block")
    net.set(box, sizex=1.5)
    stretch = net.make(comp, "transformSOP", "stretch")
    net.wire(box, stretch)
    net.set(stretch, sx=4)
    pick = net.make(comp, "switchSOP", "pick")
    net.wire(floor, pick, 0)
    net.wire(stretch, pick, 1)
    net.set(pick, input=1)
    out = net.make(comp, "nullSOP", "out1")
    net.wire(pick, out)
    net.client.layout(comp)


def build(client: BridgeClient, replace: bool = False) -> None:
    net = Net(client)
    if net.exists(ROOT):
        if not replace:
            raise SystemExit(f"{ROOT} already exists. Use --replace to delete and rebuild it.")
        client.delete_operator(ROOT)
    root = net.make("/", "baseCOMP", ROOT.lstrip("/"))
    for part in (_tiles, _routing, _looks, _broken, _control, _data, _geometry):
        part(net, root)


def remove(client: BridgeClient) -> None:
    if Net(client).exists(ROOT):
        client.delete_operator(ROOT)


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--replace", action="store_true", help=f"delete {ROOT} first")
    group.add_argument("--remove", action="store_true", help=f"delete {ROOT} and stop")
    args = parser.parse_args()
    client = BridgeClient()
    if args.remove:
        remove(client)
        print(f"removed {ROOT}")
        return
    build(client, replace=args.replace)
    print(f"built {ROOT}")


if __name__ == "__main__":
    main()
