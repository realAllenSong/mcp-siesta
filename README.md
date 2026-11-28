<h1 align="center">mcp-siesta</h1>

<p align="center">
  One shared, sleeping copy of each local MCP server for every agent session.<br/>
  Claude Code, Codex, Cursor, Gemini CLI, Claude Desktop and Pi, all through one small daemon.<br/>
  Same server names, same tools, same permission rules. Undo with one command.
</p>

<p align="center">
  <a href="README.zh.md">中文文档</a> · <a href="docs/clients.md">Client setup</a> · <a href="docs/how-it-works.md">How it works</a> · <a href="evals/">Evals</a>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/platform-macOS%20%7C%20Linux-brightgreen" alt="Platform: macOS and Linux" />
  <img src="https://img.shields.io/badge/python-3.9%2B%20stdlib%20only-informational" alt="Python 3.9+, standard library only" />
</p>

---

Every coding agent starts every configured MCP server when a session opens and keeps it running until the session
closes. Open eight Claude Code and Codex windows with eight servers each and you have 64 server processes, most of
which are never called. On the author's Mac those eight servers cost **758 MB per session**.

mcp-siesta keeps each server's entry in your client's config (same name) but points it at a ~1 MB shim. One daemon
answers the handshake and the tool lists from a cache, starts the real server the first time a tool is actually
called, shares that one copy with every session of every client, and puts it back to sleep when it has been idle.

<!-- NUMBERS -->

## Install

```sh
# Homebrew (once published to the tap)
brew install realallensong/tap/mcp-siesta

# or from the repository, with uv or pipx (needs a C compiler: Xcode Command Line Tools / build-essential)
uv tool install git+https://github.com/realAllenSong/mcp-siesta
pipx install git+https://github.com/realAllenSong/mcp-siesta
```

Python 3.9 or newer, standard library only; macOS or Linux.

## Use

```sh
mcp-siesta clients                   # which clients are here and which of their servers can move
mcp-siesta import --all --dry-run    # what would change
mcp-siesta import --all              # move every local server of every client (backups first)
mcp-siesta set chrome-devtools perSession=true   # servers that keep state get one copy per session
mcp-siesta status                    # what runs, for how many sessions, how much memory
mcp-siesta restore                   # put every entry back exactly as it was
```

New sessions use mcp-siesta; open sessions keep their own servers until you restart them. Per-client details
(variables, approvals, what stays with the client) are in [docs/clients.md](docs/clients.md).

| Client | `import` / `restore` | Tested end to end here |
| --- | --- | --- |
| Claude Code | `~/.claude.json` | `claude mcp list`: connected through the shim |
| Codex CLI | `~/.codex/config.toml` | `codex app-server`: listed the tools and called one |
| Cursor | `~/.cursor/mcp.json` | `cursor-agent mcp list-tools`: listed the tools |
| Gemini CLI | `~/.gemini/settings.json` | `gemini mcp list`: connected through the shim |
| Claude Desktop | `claude_desktop_config.json` | config only (a GUI app) |
| Pi | extension, [integrations/pi](integrations/pi/mcp-siesta.ts) | `pi --mode rpc`: listed the tools and called one |
| anything else | `mcp-siesta add` + `snippet` | |

The end-to-end runs used an isolated `HOME` and sent no prompt to any model ([evals/clients_e2e.py](evals/clients_e2e.py)).
While a Codex session and a Pi session were open at once, one daemon served both with a single server copy: a
counter tool returned 1 in Codex and 2 in Pi.

## What you give up

- **The first call waits for the server to start.** Without mcp-siesta that wait happens when the session opens;
  with it, the first tool call that needs a sleeping server waits for it (as long as the server takes to start:
  4 s for chrome-devtools here, 0.01 s for small ones). After that the copy is warm for every other session.
- **Sessions share one copy.** That is the point, and it is wrong for servers that keep per-session state: a
  browser, build or simulator defaults, a current directory. Mark those `perSession: true` (one copy per session,
  started in that session's folder). Shared servers start in their configured folder or your home, not in the
  session's project folder.
- **One daemon.** If it is killed, every shim starts a new one and reconnects within about a second; requests in
  flight at that moment are answered with an error saying they may or may not have run (read-only ones such as
  tool lists are sent again). Nothing waits for a timeout, but a tool call can fail once.
- **One environment.** A shared server runs with the environment of the session that started the daemon (minus
  per-session variables), plus its own `env`. Codex's reduced server environment does not apply.
- **Cached lists.** Tool lists come from a cache. When a server's tools change (an upgrade), its next start re-syncs
  the cache and tells open sessions (`list_changed`); `mcp-siesta refresh` does it ahead of time.
- **Not there yet:** Windows, memory limits per server, importing servers that come from plugins. mcp-ondemand has
  all three.

## Compared with other tools

<!-- COMPARISON -->

## How it works

```
Claude Code session ─ shim drawio ─┐                       ┌── drawio      one copy, shared, started on first use
Codex session ─────── shim drawio ─┼── mcp-siesta daemon ──┼── chrome      one copy per session (perSession)
Gemini / Cursor / Pi ─ shim ...  ──┘   (one per user)      └── thundertalk asleep until called
```

The shim (C, ~1 MB) pipes JSON-RPC between the client and the daemon's unix socket, starts the daemon if none
answers and reconnects if it restarts. The daemon (Python standard library) answers `initialize` and the lists from
a cache, starts servers on demand, remaps request ids and progress tokens per session, and stops a server's whole
process tree after `idle` seconds. Config edits replace the text of one entry and nothing else, so `restore` is exact.
More in [docs/how-it-works.md](docs/how-it-works.md).

## Evals

Everything above was measured with the scripts in [evals/](evals/); the raw JSON is in [evals/results/](evals/results/).

| Script | What it checks |
| --- | --- |
| `headtohead.py` | memory and latency of K sessions under four designs, synthetic or realistic server sizes |
| `stability.py` | concurrency, idle stop, server crash, daemon crash, session close |
| `clients_e2e.py` | the real clients, end to end, in an isolated HOME |
| `real_footprint.py` | what your own servers cost once started |
| `parity.py` | your real servers answer the same directly and through mcp-siesta |

Tests: `python -m pytest` (isolated HOMEs; your configs are never touched). `scripts/ci-local.sh` runs what CI runs.

## Credits

The design follows [mcp-ondemand](https://github.com/elis132/mcp-ondemand) by elis132 (MIT): a shared daemon that
answers from a cache, starts servers on first use, shares them, and stops them when idle. mcp-siesta is an
independent implementation; see [NOTICE](NOTICE).

## License

[MIT](LICENSE). Questions and reports: [issues](https://github.com/realAllenSong/mcp-siesta/issues) or
song@entropinia.com.
