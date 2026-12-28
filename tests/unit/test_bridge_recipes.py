"""The bridge's /instantiate-palette and /apply-recipe routes, run from the real source against
stand-ins for TouchDesigner. Mirrors the fake style in test_bridge_changes.py, but models every
TOP/CHOP/COMP/DAT family (not just the few test_bridge_changes.py needed) and adds
COMP.loadTox(), since the recipes and palette loading touch types that file never created.
Live behavior is covered by tests/integration/test_recipes.py.
"""

import json
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

SOURCE = (Path(__file__).parents[2] / "bridge" / "src" / "callbacks.py").read_text(encoding="utf-8")
TOKEN = "test-token-123"
BRIDGE = "/project1/td_mcp_bridge"

# Longest suffix first: "noiseCHOP" ends in both "CHOP" and (no) "OP", so a fixed-length slice
# like test_bridge_changes.py's optype[-3:] would get COMP/CHOP wrong; recipes use both.
_FAMILY_SUFFIXES = ("COMP", "CHOP", "TOP", "DAT", "SOP", "MAT")


def _split_type(optype):
    for suffix in _FAMILY_SUFFIXES:
        if optype.endswith(suffix):
            return optype[: -len(suffix)], suffix
    raise ValueError(f"unrecognised fake operator type {optype!r}")


# What a freshly created operator of each type is given, so the recipes' and
# /instantiate-palette's td_set_parameters-equivalent calls have something real to act on.
_FAKE_PARS = {
    "noiseTOP": [("amp", 0.5, "float", {})],
    "circleTOP": [(n, 0.0, "float", {}) for n in ("radiusx", "radiusy", "centerx", "centery")],
    "feedbackTOP": [("top", "", "op", {}), ("reset", False, "toggle", {})],
    "compositeTOP": [("operand", "multiply", "menu", {"menu": ["add", "over", "multiply"]})],
    "glslTOP": [("pixeldat", "", "op", {})],
    "levelTOP": [("opacity", 1.0, "float", {})],
    "audiofileinCHOP": [("file", "", "str", {}), ("mono", False, "toggle", {})],
    "analyzeCHOP": [("function", "average", "menu", {"menu": ["average", "rmspower"]})],
    "mathCHOP": [("gain", 1.0, "float", {})],
    "lfoCHOP": [("wavetype", "sin", "menu", {"menu": ["sin", "square"]}), ("frequency", 1.0, "float", {})],
    "triggerCHOP": [(n, 0.0, "float", {}) for n in ("threshup", "attack", "release")],
    "windowCOMP": [("winop", "", "op", {}), ("borders", True, "toggle", {}), ("display", 0, "int", {})],
}


class ParMode:
    CONSTANT = "ParMode.CONSTANT"
    EXPRESSION = "ParMode.EXPRESSION"
    BIND = "ParMode.BIND"
    EXPORT = "ParMode.EXPORT"


class FakeUndo:
    """Snapshots the whole fake network around each block, so undo and redo really restore it."""

    def __init__(self, world):
        self.world = world
        self.globalState = True
        self.done: list = []
        self.undone: list = []
        self._open = None
        self.callbacks = 0

    @property
    def undoStack(self):
        return [entry[0] for entry in self.done]

    def startBlock(self, name):
        self._open = (name, self.world.snapshot())

    def addCallback(self, callback, info=None):
        self.callbacks += 1

    def endBlock(self):
        if self._open is None:
            raise RuntimeError("Cannot end non existent undo operation.")
        name, before = self._open
        self._open = None
        self.done.insert(0, (name, before, self.world.snapshot()))
        self.undone.clear()

    def undo(self):
        entry = self.done.pop(0)
        self.world.restore(entry[1])
        self.undone.insert(0, entry)


class FakePar:
    def __init__(self, owner, name, value, kind="float", **extra):
        self.owner, self.name, self.val, self.kind = owner, name, value, kind
        self.expr = ""
        self.bindExpr = ""
        self.mode = ParMode.CONSTANT
        self.readOnly = False
        self.password = False
        self.exportOP = None
        self.menuNames: list = extra.get("menu") or []
        self.isMenu = kind in ("menu", "strmenu")
        self.isString = kind in ("str", "strmenu", "op")
        self.isToggle = kind == "toggle"
        self.isNumber = kind in ("float", "int", "toggle")
        self.isInt = kind == "int"
        self.isPulse = kind == "pulse"

    def eval(self):
        if self.mode == ParMode.EXPRESSION:
            if "bad" in self.expr:
                raise RuntimeError("Error in parameter " + self.name)
            return 0.5
        if self.kind == "op":
            return self.owner.world.ops.get(self.val)
        return self.val


class Pars(dict):
    def __getitem__(self, name):
        return self.get(name)


class Connector:
    def __init__(self, owner, index, is_input):
        self.owner, self.index, self.is_input = owner, index, is_input

    @property
    def connections(self):
        world = self.owner.world
        if self.is_input:
            wired = self.owner.wires
            if self.index < len(wired) and wired[self.index] is not None:
                return [Connector(world.ops[wired[self.index]], 0, False)]
            return []
        return [
            Connector(o, i, True)
            for o in world.ops.values()
            for i, source in enumerate(o.wires)
            if source == self.owner.path
        ]

    def connect(self, target):
        if self.owner.family != target.owner.family:
            raise RuntimeError("Invalid number or type of arguments.")
        wires = target.owner.wires
        wires.extend([None] * (target.index + 1 - len(wires)))
        wires[target.index] = self.owner.path


class FakeOp:
    def __init__(self, world, path, type_="base", family="COMP", inputs=9, dock=None):
        self.world, self.path, self.type, self.family = world, path, type_, family
        self.name = path.rsplit("/", 1)[-1]
        self.wires: list = []
        self.max_inputs = inputs
        self.dock = dock
        self.nodeX = self.nodeY = 0
        self.nodeWidth, self.nodeHeight = 130, 90
        self.par = Pars()
        self.text = ""
        self.storage: dict = {}

    def add(self, name, value, kind="float", **extra):
        self.par[name] = FakePar(self, name, value, kind, **extra)
        return self.par[name]

    @property
    def name(self):
        return self._name

    @name.setter
    def name(self, value):
        """Only /instantiate-palette renames after creation; re-keys the world like a real
        TouchDesigner rename would, so a later lookup by path still finds this operator."""
        self._name = value
        old_path = getattr(self, "path", None)
        if old_path is None:
            return
        new_path = old_path.rsplit("/", 1)[0] + "/" + value
        if new_path == old_path:
            return
        self.world.ops.pop(old_path, None)
        self.path = new_path
        self.world.ops[new_path] = self
        for other in self.world.ops.values():
            other.wires = [new_path if w == old_path else w for w in other.wires]

    @property
    def inputConnectors(self):
        count = self.max_inputs if self.max_inputs < 10 else len(self.wires) + 1
        return [Connector(self, i, True) for i in range(count)]

    @property
    def outputConnectors(self):
        return [Connector(self, 0, False)]

    @property
    def inputs(self):
        return [self.world.ops[p] for p in self.wires if p is not None]

    def findChildren(self, depth=None, maxDepth=None, includeUtility=False):
        prefix = self.path.rstrip("/") + "/"
        below = [o for p, o in self.world.ops.items() if p != self.path and p.startswith(prefix)]
        if depth == 1:
            below = [o for o in below if "/" not in o.path[len(prefix) :]]
        return below

    def _unique_child_path(self, wanted):
        final, number = wanted, 1
        while self.path + "/" + final in self.world.ops:
            final, number = wanted + str(number), number + 1
        return self.path + "/" + final

    def create(self, optype, name=None):
        type_, family = _split_type(optype)
        made = self.world.add(self._unique_child_path(name or (type_ + "1")), type_=type_, family=family)
        for pname, default, kind, extra in _FAKE_PARS.get(optype, []):
            made.add(pname, default, kind, **extra)
        if optype == "glslTOP":
            self.world.add(made.path + "_pixel", type_="text", family="DAT", dock=made)
        return made

    def loadTox(self, path, unwired=False, pattern=None, password=None):
        content = Path(path).read_text(encoding="utf-8").strip() if Path(path).exists() else ""
        if content == "PROTECTED" and password != "secret":
            raise RuntimeError("this component is password protected")
        made = self.world.add(self._unique_child_path(Path(path).stem), type_="base", family="COMP")
        if content == "DOCKS_HELPER":
            self.world.add(made.path + "_extra", type_="text", family="DAT", dock=made)
        return made

    def fetch(self, key, default, search=True):
        return self.storage.get(key, default)

    def store(self, key, value):
        self.storage[key] = value


class World:
    def __init__(self):
        self.ops: dict = {}
        for path, type_, family in [
            ("/", "root", "COMP"),
            ("/ui", "base", "COMP"),
            ("/sys", "base", "COMP"),
            ("/project1", "container", "COMP"),
            (BRIDGE, "base", "COMP"),
            (BRIDGE + "/cb", "text", "DAT"),
        ]:
            self.add(path, type_=type_, family=family)

    def add(self, path, type_="base", family="COMP", inputs=9, dock=None):
        made = self.ops[path] = FakeOp(self, path, type_, family, inputs, dock)
        return made

    def snapshot(self):
        return (
            dict(self.ops),
            {
                path: (
                    list(o.wires),
                    o.nodeX,
                    o.nodeY,
                    o.name,
                    o.text,
                    {n: (p.val, p.expr, p.mode) for n, p in o.par.items()},
                )
                for path, o in self.ops.items()
            },
        )

    def restore(self, snapshot):
        ops, state = snapshot
        self.ops.clear()
        self.ops.update(ops)
        for path, (wires, x, y, name, text, pars) in state.items():
            node = self.ops[path]
            node.wires, node.nodeX, node.nodeY, node.name, node.text = list(wires), x, y, name, text
            for pname, (val, expr, mode) in pars.items():
                par = node.par[pname]
                par.val, par.expr, par.mode = val, expr, mode


class Bridge:
    def __init__(self, audit_path: Path, palette_dir: Path, user_palette_dir: Path):
        self.world = World()
        self.undo = FakeUndo(self.world)
        self.audit_path = audit_path
        self.palette_dir = palette_dir
        self.user_palette_dir = user_palette_dir
        source = SOURCE.replace("__TOKEN__", TOKEN).replace("__TEST_FIXTURES__", "0")
        self.source = source.replace('"__AUDIT_LOG__"', json.dumps(str(audit_path)))

    def request(self, route, body=None, *, method="POST"):
        ns = {
            "op": lambda path: self.world.ops.get(path),
            "parent": lambda: self.world.ops[BRIDGE],
            "app": SimpleNamespace(
                build="1",
                version="2",
                paletteFolder=str(self.palette_dir),
                userPaletteFolder=str(self.user_palette_dir),
            ),
            "families": {},
            "ui": SimpleNamespace(undo=self.undo),
            "ParMode": ParMode,
        }
        exec(compile(self.source, "callbacks.py", "exec"), ns)  # noqa: S102
        sent = {
            "uri": route,
            "pars": {},
            "method": method,
            "Host": "127.0.0.1:9991",
            "Content-Type": "application/json",
            "Authorization": "Bearer " + TOKEN,
            "data": json.dumps(body or {}).encode(),
        }
        response: dict = {}
        ns["onHTTPRequest"](None, sent, response)
        return response["statusCode"], json.loads(response["data"])

    def change(self, route, **body):
        status, reply = self.request(route, body)
        assert status == 200, reply
        return reply["result"]

    def audit(self):
        if not self.audit_path.exists():
            return []
        return [json.loads(line) for line in self.audit_path.read_text().splitlines()]


@pytest.fixture
def bridge(tmp_path):
    return Bridge(
        tmp_path / "logs" / "audit.jsonl", tmp_path / "builtin_palette", tmp_path / "user_palette"
    )


def _write_tox(root: Path, relative: str, content: str = ""):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _project1_untouched(bridge):
    """True if /project1 has only the bridge's own pre-existing children (nothing was added)."""
    return {o.path for o in bridge.world.ops["/project1"].findChildren()} == {BRIDGE, BRIDGE + "/cb"}


# --- /instantiate-palette ------------------------------------------------------------------


def test_instantiate_palette_loads_a_component_and_reports_metadata(bridge):
    _write_tox(bridge.palette_dir, "Mapping/kantanMapper.tox")

    result = bridge.change("/instantiate-palette", parent="/project1", name="kantanMapper")

    assert result["path"] == "/project1/kantanMapper"
    assert result["name"] == "kantanMapper"
    assert result["requested_name"] == "kantanMapper"
    assert result["category"] == "Mapping"
    assert result["source"] == "builtin"
    assert result["family"] == "COMP"
    assert result["renamed"] is False
    assert result["also_created"] == []
    assert result["undo_label"].startswith("td-mcp ")


def test_instantiate_palette_user_palette_is_found_and_tagged(bridge):
    _write_tox(bridge.user_palette_dir, "myTool.tox")

    result = bridge.change("/instantiate-palette", parent="/project1", name="myTool")

    assert result["source"] == "user" and result["category"] is None


def test_instantiate_palette_unknown_name_suggests_closest(bridge):
    _write_tox(bridge.palette_dir, "UI/popMenu.tox")

    result = bridge.change("/instantiate-palette", parent="/project1", name="popmenu")

    assert "no palette component named 'popmenu'" in result["error"]
    assert "popMenu" in result["error"]


def test_instantiate_palette_ambiguous_name_lists_categories(bridge):
    _write_tox(bridge.palette_dir, "UI/operatorPath.tox")
    _write_tox(bridge.palette_dir, "UI/Basic Widgets/operatorPath.tox")

    result = bridge.change("/instantiate-palette", parent="/project1", name="operatorPath")

    assert "2 palette components are named 'operatorPath'" in result["error"]
    assert "UI" in result["error"] and "UI/Basic Widgets" in result["error"]
    assert _project1_untouched(bridge)


def test_instantiate_palette_category_disambiguates(bridge):
    _write_tox(bridge.palette_dir, "UI/operatorPath.tox")
    _write_tox(bridge.palette_dir, "UI/Basic Widgets/operatorPath.tox")

    result = bridge.change(
        "/instantiate-palette", parent="/project1", name="operatorPath", category="UI"
    )

    assert result["category"] == "UI"


def test_instantiate_palette_refuses_a_category_with_no_match(bridge):
    _write_tox(bridge.palette_dir, "UI/operatorPath.tox")

    result = bridge.change(
        "/instantiate-palette", parent="/project1", name="operatorPath", category="Nope"
    )

    assert "no palette component named 'operatorPath'" in result["error"]


def test_instantiate_palette_refuses_a_non_comp_parent(bridge):
    bridge.world.add("/project1/t1", type_="constant", family="TOP")
    _write_tox(bridge.palette_dir, "search.tox")

    result = bridge.change("/instantiate-palette", parent="/project1/t1", name="search")

    assert "Palette components can only be loaded inside a COMP" in result["error"]


def test_instantiate_palette_rename_renames_the_loaded_component(bridge):
    _write_tox(bridge.palette_dir, "search.tox")

    result = bridge.change(
        "/instantiate-palette", parent="/project1", name="search", rename="finder"
    )

    assert result["path"] == "/project1/finder" and result["renamed"] is False


def test_instantiate_palette_rejects_a_bad_rename(bridge):
    _write_tox(bridge.palette_dir, "search.tox")

    result = bridge.change(
        "/instantiate-palette", parent="/project1", name="search", rename="not valid!"
    )

    assert "letters, digits and underscores" in result["error"]


def test_instantiate_palette_load_failure_is_refused_and_nothing_changes(bridge):
    _write_tox(bridge.palette_dir, "locked.tox", content="PROTECTED")

    result = bridge.change("/instantiate-palette", parent="/project1", name="locked")

    assert "password protected" in result["error"]
    assert _project1_untouched(bridge)
    assert bridge.undo.undoStack == []


def test_instantiate_palette_reports_a_docked_helper_in_also_created(bridge):
    _write_tox(bridge.palette_dir, "withHelper.tox", content="DOCKS_HELPER")

    result = bridge.change("/instantiate-palette", parent="/project1", name="withHelper")

    assert result["also_created"] == [result["path"] + "_extra"]


def test_instantiate_palette_default_origin_is_right_of_existing_nodes(bridge):
    existing = bridge.world.add("/project1/old", type_="base", family="COMP")
    existing.nodeX, existing.nodeY, existing.nodeWidth = 100, 40, 50
    _write_tox(bridge.palette_dir, "search.tox")

    result = bridge.change("/instantiate-palette", parent="/project1", name="search")

    assert (result["x"], result["y"]) == (100 + 50 + 80, 40)  # LAYOUT_GAP_X == 80


def test_instantiate_palette_honors_an_explicit_position(bridge):
    _write_tox(bridge.palette_dir, "search.tox")

    result = bridge.change("/instantiate-palette", parent="/project1", name="search", x=500, y=5)

    assert (result["x"], result["y"]) == (500, 5)


def test_instantiate_palette_is_one_undo_entry_logged_before_and_after(bridge):
    _write_tox(bridge.palette_dir, "search.tox")

    result = bridge.change("/instantiate-palette", parent="/project1", name="search")

    assert bridge.undo.undoStack == [result["undo_label"]]
    started, finished = bridge.audit()
    assert (started["event"], finished["event"]) == ("started", "ok")
    assert started["action"] == "instantiate-palette"


def test_instantiate_palette_rejects_unknown_fields(bridge):
    result = bridge.change(
        "/instantiate-palette", parent="/project1", name="search", bogus=True
    )
    assert "unknown field(s): bogus" in result["error"]


def test_instantiate_palette_audit_log_is_private_to_the_user(bridge):
    _write_tox(bridge.palette_dir, "search.tox")
    bridge.change("/instantiate-palette", parent="/project1", name="search")
    assert stat.S_IMODE(bridge.audit_path.stat().st_mode) == 0o600


# --- /apply-recipe --------------------------------------------------------------------------


def test_apply_recipe_unknown_recipe_lists_available(bridge):
    result = bridge.change("/apply-recipe", parent="/project1", recipe="nope")
    assert "unknown recipe 'nope'" in result["error"] and "feedback_loop" in result["error"]


def test_apply_recipe_rejects_unknown_option(bridge):
    result = bridge.change(
        "/apply-recipe", parent="/project1", recipe="feedback_loop", options={"bogus": 1}
    )
    assert "unknown field(s): bogus" in result["error"]


def test_apply_recipe_refuses_a_non_comp_parent(bridge):
    bridge.world.add("/project1/t1", type_="constant", family="TOP")
    result = bridge.change("/apply-recipe", parent="/project1/t1", recipe="feedback_loop")
    assert "Recipes can only be built inside a COMP" in result["error"]


def test_apply_recipe_feedback_loop_builds_the_expected_network(bridge):
    result = bridge.change("/apply-recipe", parent="/project1", recipe="feedback_loop")

    ops = {role: bridge.world.ops[path] for role, path in result["nodes"].items()}
    source, feedback, decay, composite = (
        ops[role] for role in ("source", "feedback", "decay", "composite")
    )
    assert feedback.inputs == [source]
    assert decay.inputs == [feedback]
    assert composite.inputs == [source, decay]  # the new frame is the top layer
    assert feedback.par["top"].val == composite.path
    assert feedback.par["reset"].val is False
    assert composite.par["operand"].val == "over"
    assert 0 < decay.par["opacity"].val < 1  # without a fade the trail never clears
    assert source.par["centerx"].mode == source.par["centery"].mode == ParMode.EXPRESSION
    assert result["primary_output"] == composite.path
    assert result["recipe"] == "feedback_loop"


def test_apply_recipe_glsl_invert_pass_reuses_the_docked_pixel_dat(bridge):
    result = bridge.change("/apply-recipe", parent="/project1", recipe="glsl_invert_pass")

    nodes = result["nodes"]
    world = bridge.world
    glsl = world.ops[nodes["glsl"]]
    shader = world.ops[nodes["shader"]]
    assert shader.path == glsl.path + "_pixel"  # the auto-docked DAT, not a second one
    assert "TDOutputSwizzle" in shader.text
    assert glsl.par["pixeldat"].val == shader.path
    assert glsl.inputs == [world.ops[nodes["source"]]]
    assert result["also_created"] == []  # the docked DAT is already listed under "nodes"


def test_apply_recipe_audio_reactive_chain_sets_the_file_option(bridge):
    result = bridge.change(
        "/apply-recipe",
        parent="/project1",
        recipe="audio_reactive_chain",
        options={"audio_file": "/tmp/beat.wav"},
    )

    ops = {role: bridge.world.ops[path] for role, path in result["nodes"].items()}
    audio, loudness, gain, visual = (ops[role] for role in ("audio", "loudness", "gain", "visual"))
    assert audio.par["file"].val == "/tmp/beat.wav"
    assert audio.par["mono"].val is True
    assert loudness.inputs == [audio] and gain.inputs == [loudness]
    assert loudness.par["function"].val == "rmspower"
    assert visual.par["amp"].expr == f"op({gain.path!r})[0]"
    assert visual.par["amp"].mode == ParMode.EXPRESSION


def test_apply_recipe_audio_reactive_chain_rejects_an_empty_file_option(bridge):
    result = bridge.change(
        "/apply-recipe", parent="/project1", recipe="audio_reactive_chain", options={"audio_file": ""}
    )
    assert "audio_file must be a non-empty string" in result["error"]


def test_apply_recipe_projector_output_window_sets_options(bridge):
    result = bridge.change(
        "/apply-recipe",
        parent="/project1",
        recipe="projector_output_window",
        options={"display": 1},
    )

    nodes = result["nodes"]
    world = bridge.world
    window = world.ops[nodes["window"]]
    assert window.par["winop"].val == nodes["source"]
    assert window.par["borders"].val is False
    assert window.par["display"].val == 1
    assert window.inputs == []  # linked by parameter, never wired
    assert result["primary_output"] == nodes["source"]


def test_apply_recipe_projector_output_window_rejects_a_non_integer_display(bridge):
    result = bridge.change(
        "/apply-recipe",
        parent="/project1",
        recipe="projector_output_window",
        options={"display": "zero"},
    )
    assert "display must be an integer" in result["error"]


def test_apply_recipe_installation_trigger_response_builds_the_expected_network(bridge):
    result = bridge.change(
        "/apply-recipe", parent="/project1", recipe="installation_trigger_response"
    )

    nodes = result["nodes"]
    world = bridge.world
    trigger, envelope = world.ops[nodes["trigger"]], world.ops[nodes["envelope"]]
    source, response = world.ops[nodes["source"]], world.ops[nodes["response"]]
    assert envelope.inputs == [trigger]
    assert response.inputs == [source]
    assert trigger.par["wavetype"].val == "square"
    assert envelope.par["threshup"].val == 0.5
    assert response.par["opacity"].expr == f"op({envelope.path!r})[0]"
    assert result["primary_output"] == response.path


def test_apply_recipe_default_origin_is_right_of_existing_nodes(bridge):
    existing = bridge.world.add("/project1/old", type_="base", family="COMP")
    existing.nodeX, existing.nodeY, existing.nodeWidth = 100, 40, 50

    result = bridge.change("/apply-recipe", parent="/project1", recipe="feedback_loop")

    world = bridge.world
    source = world.ops[result["nodes"]["source"]]
    assert source.nodeX == 100 + 50 + 80 and source.nodeY == 40 + 100  # recipe's own +100 offset


def test_apply_recipe_honors_an_explicit_origin(bridge):
    result = bridge.change("/apply-recipe", parent="/project1", recipe="feedback_loop", x=1000, y=20)

    world = bridge.world
    feedback = world.ops[result["nodes"]["feedback"]]
    assert (feedback.nodeX, feedback.nodeY) == (1000, 20)  # feedback sits at the recipe's origin


def test_apply_recipe_is_one_undo_entry_logged_before_and_after(bridge):
    result = bridge.change("/apply-recipe", parent="/project1", recipe="feedback_loop")

    assert bridge.undo.undoStack == [result["undo_label"]]
    started, finished = bridge.audit()
    assert (started["event"], finished["event"]) == ("started", "ok")
    assert started["action"] == "apply-recipe" and started["request"]["recipe"] == "feedback_loop"


def test_apply_recipe_nothing_changes_when_undo_is_disabled(bridge):
    bridge.undo.globalState = False
    result = bridge.change("/apply-recipe", parent="/project1", recipe="feedback_loop")
    assert "undo is disabled" in result["error"]
    assert _project1_untouched(bridge)


def test_apply_recipe_nothing_changes_when_the_audit_log_cannot_be_written(tmp_path):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("")
    bridge = Bridge(blocker / "audit.jsonl", tmp_path / "builtin_palette", tmp_path / "user_palette")

    result = bridge.change("/apply-recipe", parent="/project1", recipe="feedback_loop")

    assert "cannot write the audit log" in result["error"]
    assert _project1_untouched(bridge) and bridge.undo.undoStack == []
