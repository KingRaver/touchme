# Phase 5 Results: exec and events

Type: research
Status: complete-with-open-items (see "Not tested")
Last verified: 2026-12-28 at `b9cf70c`

`td_exec_python` and `td_get_events` against TouchDesigner **2025.33230** (macOS, arm64, non-commercial license), on the uncommitted working tree over `a1fe4d9` (bridge API 0.7.0). All live runs used a `--test-fixtures` bridge on port 9992 in a second TouchDesigner instance, so the operator's own session was not touched. The verified code is committed as `c51b302`.

## Found while building

| Behavior | Observed |
|---|---|
| **Line tracing misses some endless loops** | With `sys.settrace` and line events only, `while True: pass`, `while 1: continue`, the same loop inside a function, and inside a class body never stopped (TouchDesigner's Python 3.11.15, and 3.11.2). With `frame.f_trace_opcodes` set, all ten loop shapes tried stopped. |
| **Frame callbacks stop when the timeline is paused** | An Execute DAT's `onFrameStart` sent events while playing and none while paused; `absTime.frame` did not advance in 6 s. |
| `run()` with `delayRef=op.TDResources` | Keeps firing while paused, as the offline help's Run Command Examples page describes. |

## Live

| Check | Observed |
|---|---|
| Whole integration suite | 116 passed in one run, including the 6 in `tests/integration/test_exec_events.py`. |
| Toggle after reopening | A project saved with the toggle on came back with `td_exec_python` refused. |
| Time limit and `time.sleep` | A 3 s sleep under a 1 s limit ran all 3 s, then was reported as timed out. |
| Wrong token on the WebSocket | An error message, then the connection was closed. |
| Client that never authenticates | Received nothing while another received an event. |
| Idle subscription | Still connected after 65 s, and the next edit arrived. |
| Cost of one check | 0.2 ms with 1,000 Null TOPs and no errors (first run 0.6 ms). |
| One node dragged by hand | One `edit` event labelled `Move Node`. |
| **Allow td_exec_python** switched on and off by hand | Two `edit` events labelled `Parameter Change`, 5 s apart. |
| **Allow td_exec_python** switched on by hand, then `1 + 1` | Ran and returned `2`. |

The last three rows were run on 2026-12-28 on a normal build from `b9cf70c`, port 9991, with the operator making the edits.

## Not tested

- Other edits made by hand (wiring, creating, deleting).
- The cost of a check on a project with many errors, or on a large real project.
- Windows, other builds, and two servers subscribed at once (unit tests only).
