# How mcp-siesta works

```
Claude Code session 1 ─ mcp-siesta-shim drawio ─┐
Claude Code session 2 ─ mcp-siesta-shim drawio ─┤                    ┌── drawio      one copy, shared, started on first use
Codex session 1 ────── mcp-siesta-shim drawio ─┼── mcp-siesta daemon ┼── chrome      one copy per session (perSession)
Cursor / Gemini / Pi ── mcp-siesta-shim ...  ──┘   (one per user)     └── thundertalk  asleep: not running until called
```

**The shim** (`src/mcp_siesta/shim.c`, ~400 lines of C, about 1 MB resident) is what a client starts in place of the
server: `mcp-siesta-shim <key>`. It connects to the daemon's unix socket, says which server it stands for and from
which folder, and then copies whole JSON-RPC lines both ways. If no daemon answers it starts one (double fork and
`setsid`, so closing a session never takes the daemon with it). If the daemon goes away it reconnects without the
client noticing: requests that were in flight are either sent again (`initialize`, the lists, `ping`: they change
nothing) or answered at once with an error saying the call may or may not have run (a tool call is never repeated
behind your back).

**The daemon** (`src/mcp_siesta/core.py`, Python standard library, asyncio) keeps:

- a **cache** per server (`~/.mcp-siesta/cache/<key>.json`): its `initialize` answer, tools, prompts, resources and
  resource templates, and its answer to `server/discover`. A new session's handshake and lists are answered from it
  in a few milliseconds, without starting anything. The cache key is a hash of the command, arguments and
  environment (values are hashed, never written), so a changed server is relearned.
- **backends**: a server process is started on the first request that needs it (a tool call, a prompt, a resource
  read), initialized once, and shared by every session of every client that uses the same key. Request ids and
  progress tokens are remapped per session, cancellations are passed on, and `list_changed` notifications re-sync
  the cache and are passed to every session of that server.
- **idle stop**: after `idle` seconds with nothing in flight (600 by default) the server's whole process tree is
  stopped (TERM, then KILL after 3 s), including children that outlived their parent, such as a browser. The tree is
  remembered with start times, so a reused pid is never signalled.
- **perSession** servers: one copy per session, started in that session's folder and stopped when the session ends.

**Config edits** (`clients.py`, `jsonspan.py`, `tomlspan.py`) parse each client's file while keeping the text span of
every entry, so `import` swaps the text of one entry and `restore` swaps it back. Nothing else in the file is
rewritten. Claude Code's file is edited under the lock Claude Code itself uses.

## Files

```
~/.mcp-siesta/
  bin/mcp-siesta-shim      the shim the client configs point at (a stable path across upgrades)
  bin/mcp-siestad          starts the daemon (written by `mcp-siesta install`)
  lib/mcp_siesta/          the daemon's code, copied at install so upgrades and uninstalls never break sessions
  servers.json             key -> command, args, env, cwd, idle, perSession, ...
  imports.json             what `import` changed in which client file, and the original text, for `restore`
  cache/                   tool lists per server
  backups/<time>/<client>/ a copy of every client file before each change
  daemon.log               starts, stops, sessions, errors
  daemon.sock              the socket (in /tmp/mcp-siesta-<uid>/ when this path would be too long for a socket)
```

## Security

The socket's directory is only accessible to you (mode 0700), and so are the runtime files. The daemon makes no
network connections of its own; it talks to servers over stdio exactly as the client did. Environment values are
never written to the cache. A shared server runs with the environment of the session that started the daemon,
without variables that belong to one session (`CLAUDE_CODE_SESSION_ID`, `CODEX_*`, `*_SESSION_TOKEN`, ...).

## Platforms

macOS and Linux (process trees from `ps` on macOS, `/proc` on Linux). Not Windows: the shim and daemon use unix
sockets, `fork` and process groups.
