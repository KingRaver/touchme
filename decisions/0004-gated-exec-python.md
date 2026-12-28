# 0004: `td_exec_python` ships, off by default

Type: decision
Status: complete
Last verified: 2026-12-28 at `a1fe4d9`

Approved by the operator on 2026-12-28. Answers Q4 of `plans/TD_MCP_BUILD.md`.

## Decision

Ship `td_exec_python`, refused unless a person turns on **Allow td_exec_python** on the Security page of the bridge component. Every run is written to the audit log in full before it starts, has a time limit, and is one undo block.

## Why

No gap that needs it had been found while building the typed tools, and leaving it out was the default. The operator chose to have it available.

## What the gate does and does not do

- The toggle is created off, and switched off again every time the bridge's web server starts, including when a saved project is reopened.
- The typed change tools refuse to touch the bridge component, so they cannot turn it on.
- It is a guard against mistakes, not against a hostile caller. A parameter expression set with `td_set_parameters` is Python run by TouchDesigner and could turn the toggle on (`decisions/0003-bridge-auth-bearer-over-loopback.md`).

## Trade-offs accepted

- The time limit is a Python trace function. It cannot interrupt one long call into TouchDesigner or C (a `time.sleep`, a heavy cook), and code that catches `BaseException` escapes it. TouchDesigner is frozen while code runs.
- A failed or timed-out run is rolled back only as far as TouchDesigner's undo records it. Files, processes and network traffic stay.
