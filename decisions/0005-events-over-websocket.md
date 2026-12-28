# 0005: Events are pushed over WebSocket and read by a tool

Type: decision
Status: complete
Last verified: 2026-12-28 at `c51b302`

Built at the operator's request on 2026-12-28. It takes up the alternative `decisions/0002-stdio-server-http-bridge.md` kept in reserve. Requests still go over HTTP as that record says.

## Decision

- The bridge's Web Server DAT also accepts a WebSocket on the same port. A client's first message carries the bearer token.
- While someone is subscribed, the bridge checks about once a second and pushes what changed: undo entries this server did not make, and errors and warnings appearing or clearing.
- The server buffers what arrives and hands it over through `td_get_events`, which can wait up to 30 seconds for something to happen.

## Why

- A tool call is the dependable way to put something in front of the model, so the server holds events until one asks.
- The undo stack shows the user's edits without adding watchers to their network. It carries labels only, not which operator changed.
- The checks are scheduled with `run()` against `op.TDResources`, because a frame callback stops when the timeline is paused (`research/PHASE5_EXEC_EVENTS_RESULTS.md`).

## Trade-offs accepted

- Nothing is recorded before the first `td_get_events` call, or while the connection is down.
- TouchDesigner passes the WebSocket callbacks no headers, so Host and Origin are not checked there as they are for HTTP. A web page can open the socket, but without the token it is sent nothing.
