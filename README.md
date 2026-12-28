# touchme: a TouchDesigner MCP server

A local MCP server (Python, FastMCP, stdio) that lets Claude see, build and iterate on TouchDesigner projects, through a small bridge component running inside TouchDesigner.

Progress is tracked only in [plans/TD_MCP_BUILD.md](plans/TD_MCP_BUILD.md).

## Where things live

| Folder | Holds | Question it answers |
|---|---|---|
| [plans/](plans/README.md) | Build plans, open or closed | What is being built |
| [specs/](specs/README.md) | Architecture and tool catalog | How must it behave |
| [decisions/](decisions/README.md) | Decision records | Why is it this way |
| [research/](research/README.md) | Verified facts and reference notes | What did we look at |
| [guides/](guides/README.md) | How to install, run, test | How do I use this |

Folders for audits and incidents are created when the first one is written. Code lives in `src/td_mcp/` (the server), `bridge/` (the TouchDesigner side), `tests/` and `evals/` (the question set and the network it asks about). The planned layout is in [specs/ARCHITECTURE.md](specs/ARCHITECTURE.md).

## Development

Needs `uv` and, for the live checks, TouchDesigner (the build in [research/TD_ENVIRONMENT.md](research/TD_ENVIRONMENT.md)).

```
uv sync
uv run ruff check . && uv run pyright && uv run pytest        # unit tests, no TouchDesigner needed

python3 bridge/build_spike.py --test-fixtures                 # builds bridge/build/td_mcp_bridge.tox (gitignored, private, embeds a fresh token)
# open that .tox in TouchDesigner, then:
export TD_MCP_TOKEN_FILE=$PWD/bridge/build/token.txt
uv run pytest tests/integration -m integration -p no:cacheprovider
```

`--test-fixtures` adds routes the integration tests need, including one that turns `td_exec_python` on. With or without it, the bridge can change the open project; the integration tests create and delete `/td_mcp_test`, `/td_mcp_data_test`, `/td_mcp_describe_check`, `/td_mcp_exec_test`, `/td_eval` and `/td_mcp_visual` and leave entries in the undo history. They also move the timeline and leave its range at 1 to 600, so run them on a throwaway project. The documentation search tests need only an installed TouchDesigner, not a running one. The `.tox` is built from `bridge/src/callbacks.py`: rebuild and reopen it after any change to that file, or TouchDesigner keeps running the old copy.

The visual regression tests compare captures with the images in `tests/golden/`. After a deliberate change, or on another GPU or TouchDesigner build, record them again with `TD_MCP_UPDATE_GOLDEN=1` and look at each one before committing.

To try the questions in `evals/td_eval.xml` yourself, build the network they ask about (`--replace` rebuilds it, `--remove` deletes it):

```
uv run python evals/build_fixture.py
```
