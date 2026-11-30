<h1 align="center">mcp-siesta</h1>

<p align="center">
  One shared, sleeping copy of each local MCP server for every agent session.<br/>
  Claude Code, Codex, Cursor, Gemini CLI, Claude Desktop and Pi, all through one small daemon.<br/>
  Same server names, same tools, same permission rules. Undo with one command.
</p>

<p align="center">
  <b>83 agent-session connections to 12 local MCP servers: 7.7 GB if each starts its own copy, 0.10 GB behind mcp-siesta.</b><br/>
  The author's Mac on a normal working day, at a moment when every server was asleep. In a controlled run with 8 sessions<br/>
  and 8 servers: 6.0 GB without it, 86 MB idle, 3.9 GB with every server called in every session. <a href="#what-it-saves">How it was measured</a>
</p>

<p align="center">
  <a href="README.zh.md">中文文档</a> · <a href="#install">Install</a> · <a href="docs/clients.md">Client setup</a> · <a href="docs/how-it-works.md">How it works</a> · <a href="evals/">Evals</a> · <a href="CHANGELOG.md">Changelog</a>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-blue.svg" alt="AGPL-3.0 License" /></a>
  <img src="https://img.shields.io/badge/platform-macOS%20%7C%20Linux-brightgreen" alt="Platform: macOS and Linux" />
  <img src="https://img.shields.io/badge/python-3.9%2B%20stdlib%20only-informational" alt="Python 3.9+, standard library only" />
  <a href="https://github.com/realAllenSong/mcp-siesta/releases/latest"><img src="https://img.shields.io/github/v/release/realAllenSong/mcp-siesta?color=orange" alt="Latest release" /></a>
  <a href="https://github.com/realAllenSong/mcp-siesta/actions/workflows/ci.yml"><img src="https://github.com/realAllenSong/mcp-siesta/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
</p>

<p align="center">
  <img src="docs/assets/demo.gif" width="900" alt="Eight agent sessions (Claude Code, Codex, Cursor, Gemini CLI, Pi) each start their own eight MCP servers: 64 processes, 6.0 GB. With mcp-siesta the copies collapse into one shared, sleeping copy of each server behind one daemon: 86 MB idle. A tool call from one session wakes drawio once, for every session." />
  <br/><sub>An animated explainer of the measured result (<a href="evals/">evals/</a>: 8 sessions × 8 servers sized like real ones, M3 Max, idle after the handshake). Source: <a href="promo/hero/hero.html">promo/hero/hero.html</a>. A terminal recording of the real commands: <code>vhs promo/demo.tape</code>.</sub>
</p>

---

Every coding agent starts every configured MCP server when a session opens and keeps it running until the session
closes. Open eight Claude Code and Codex windows with eight servers each and you have 64 server processes, most of
which are never called. On the author's Mac those eight servers cost **758 MB per session**.

mcp-siesta keeps each server's entry in your client's config (same name) but points it at a ~1 MB shim. One daemon
answers the handshake and the tool lists from a cache, starts the real server the first time a tool is actually
called, shares that one copy with every session of every client, and puts it back to sleep when it has been idle.
It follows the design of [mcp-ondemand](https://github.com/elis132/mcp-ondemand) and is an alternative to it and to
per-session lazy proxies (mcp-lazy, mcp-hotswap, mcp-snooze); see [Compared with other tools](#compared-with-other-tools).

## What it saves

Eight servers, measured on an M3 Max (36 GB). The stand-in servers weigh what the author's real ones do:
chrome-devtools 207 MB and MobileBuildMCP 244 MB (both one copy per session, because they keep state), plus drawio
142, thundertalk 85, rosetta-memory 60, startup-os 12, pencil 6 and asmo 2 MB (shared). Memory is the
`phys_footprint` of every process the sessions cause.

| Open sessions | 1 | 8 | 32 |
| --- | ---: | ---: | ---: |
| No gateway | 764 MB | 6.0 GB | 23.9 GB* |
| mcp-siesta, idle (nothing called yet) | 28 MB | 86 MB | 282 MB |
| mcp-siesta, every server called in every session | 792 MB | 3.9 GB | 14.7 GB* |

<sub>* extrapolated from the measured 4 and 8 sessions (memory grows linearly), not run, to keep the Mac usable.</sub>

<p align="center"><img src="docs/assets/memory-realistic.svg" width="900" alt="Memory against open sessions for four designs, idle and with every server used: mcp-siesta stays lowest in both" /></p>

- **Idle sessions cost about 1 MB per server.** That is the shim. The daemon adds about 20 MB once.
- **A new session's handshake takes 9.5 ms.** It is answered from the cache. Without a gateway it takes 717 ms, because
  every server starts first.
- **A server another session already started answers its first call in 1.3 ms.** One copy serves every session and
  every client. With one proxy per session, each session waits 606 ms for its own copy. (Synthetic profile, 16
  sessions.)
- **The worst case still saves memory.** With every server called in every session, it saves about 35 % here. The two
  per-session servers (451 MB per session) are what remain. With only shared servers it is 333 MB against 1.9 GB at 8
  sessions (synthetic profile below).

<details>
<summary>All numbers: realistic profile (the 8 servers above)</summary>

| Memory, idle, after the handshake | 1 session | 2 sessions | 4 sessions | 8 sessions | 16 sessions | 32 sessions |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| no gateway | 764 MB | 1.5 GB | 3.0 GB | 6.0 GB | 11.9 GB* | 23.9 GB* |
| proxy per server per session (ref.) | 53 MB | 109 MB | 207 MB | 425 MB | 844 MB | 1.6 GB |
| mcp-ondemand-style (ref.) | 107 MB | 156 MB | 256 MB | 454 MB | 851 MB | 1.6 GB |
| **mcp-siesta** | 28 MB | 33 MB | 52 MB | 86 MB | 150 MB | 282 MB |

| Memory, every server called once per session | 1 session | 2 sessions | 4 sessions | 8 sessions | 16 sessions | 32 sessions |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| no gateway | 764 MB | 1.5 GB | 3.0 GB | 6.0 GB | 11.9 GB* | 23.9 GB* |
| proxy per server per session (ref.) | 821 MB | 1.6 GB | 3.2 GB | 6.4 GB | 12.8 GB* | 25.7 GB* |
| mcp-ondemand-style (ref.) | 871 MB | 1.3 GB | 2.3 GB | 4.3 GB | 8.2 GB* | 16.0 GB* |
| **mcp-siesta** | 792 MB | 1.2 GB | 2.1 GB | 3.9 GB | 7.5 GB* | 14.7 GB* |

| Latency (median) | handshake, all sessions | handshake, sessions after the first | first call, cold server | first call, server another session started | sessions share server state |
| --- | ---: | ---: | ---: | ---: | :---: |
| no gateway | 716.9 ms | 716.9 ms | 0.4 ms | 0.2 ms | no |
| proxy per server per session (ref.) | 34.3 ms | 34.3 ms | 714.8 ms | 763.5 ms | no |
| mcp-ondemand-style (ref.) | 69.8 ms | 69.5 ms | 706.5 ms | 0.7 ms | yes |
| **mcp-siesta** | 9.5 ms | 9.3 ms | 716.5 ms | 42.8 ms | yes |

<sub>darwin arm64, phys_footprint, 2026-11-28; K = 8 for latency. * extrapolated from the two largest measured K (memory is linear in K), not run.</sub>

The cold first call is the server's own start time: chrome-devtools takes 4 s, and the median over the 8 servers is
about 0.7 s, in every design. "A server another session started" is 42.8 ms here for mcp-siesta: the measurement fires
all 56 calls of the other 7 sessions at once, and 14 of them start per-session copies at the same moment.
</details>

<details>
<summary>All numbers: synthetic profile (8 shared servers of 30 MB, 0.5 s start)</summary>

| Memory, idle, after the handshake | 1 session | 4 sessions | 8 sessions | 16 sessions | 32 sessions |
| --- | ---: | ---: | ---: | ---: | ---: |
| no gateway | 241 MB | 961 MB | 1.9 GB | 3.8 GB | 7.5 GB* |
| proxy per server per session (ref.) | 53 MB | 217 MB | 442 MB | 842 MB | 1.6 GB |
| mcp-ondemand-style (ref.) | 107 MB | 256 MB | 453 MB | 851 MB | 1.6 GB |
| **mcp-siesta** | 27 MB | 53 MB | 88 MB | 150 MB | 278 MB |

| Memory, every server called once per session | 1 session | 4 sessions | 8 sessions | 16 sessions | 32 sessions |
| --- | ---: | ---: | ---: | ---: | ---: |
| no gateway | 241 MB | 962 MB | 1.9 GB | 3.8 GB | 7.5 GB* |
| proxy per server per session (ref.) | 296 MB | 1.2 GB | 2.4 GB | 4.7 GB | 9.3 GB* |
| mcp-ondemand-style (ref.) | 348 MB | 498 MB | 698 MB | 1.1 GB | 1.9 GB |
| **mcp-siesta** | 271 MB | 297 MB | 333 MB | 399 MB | 532 MB |

| Latency (median) | handshake, all sessions | handshake, sessions after the first | first call, cold server | first call, server another session started | sessions share server state |
| --- | ---: | ---: | ---: | ---: | :---: |
| no gateway | 541.6 ms | 541.5 ms | 0.3 ms | 0.2 ms | no |
| proxy per server per session (ref.) | 35.3 ms | 35.3 ms | 535.7 ms | 606.2 ms | no |
| mcp-ondemand-style (ref.) | 67.2 ms | 66.7 ms | 538.6 ms | 0.7 ms | yes |
| **mcp-siesta** | 13.3 ms | 12.9 ms | 553.8 ms | 1.3 ms | yes |

<sub>darwin arm64, phys_footprint, 2026-11-28; K = 16 for latency. * extrapolated from the two largest measured K (memory is linear in K), not run.</sub>
</details>

Reliability, from `evals/stability.py` at 16 sessions × 8 servers:
- **Concurrency:** 3,200 concurrent calls, none wrong or missing; p99 6.4 ms.
- **Idle stop:** an idle server is stopped and restarts on the next call.
- **Server crash:** a killed server is replaced on the next call.
- **Daemon crash:** a killed daemon is replaced, and all 32 connections recovered in 0.97 s. The one call in flight was
  told to retry; nothing was lost, and no server process was left behind.
- **Session close:** closing a session keeps shared servers running and stops its own per-session copies.

All 5 checks passed.

### In daily use

On the author's Mac on 2026-11-29, after a few days of normal work across Claude Code, the Claude desktop app and
Codex: **83 session connections to 12 local servers**. Started directly, each connection runs its own copy:
**7.7 GB**. Behind mcp-siesta the same sessions cost **0.10 GB** (the daemon plus one ~1 MB shim per connection),
because no server was running at that moment; a server starts on its first call and stops when idle. Counted with
`evals/real_usage.py` from the daemon's live status and each server's measured size (one server without a
measurement is left out).

## Install

```sh
# Homebrew
brew install realallensong/tap/mcp-siesta

# or from the repository, with uv or pipx (needs a C compiler: Xcode Command Line Tools / build-essential)
uv tool install git+https://github.com/realAllenSong/mcp-siesta
pipx install git+https://github.com/realAllenSong/mcp-siesta
```

Python 3.9 or newer, standard library only; macOS or Linux. Tested on macOS (M3 Max) and on Linux (Debian, GCC 14,
Python 3.12, arm64): all tests and the 5 stability checks pass on both.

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

### Per client

<details>
<summary><b>Claude Code</b>: user-scope servers in <code>~/.claude.json</code></summary>

`mcp-siesta import --all --client claude-code`, then start new sessions. Tool names (`mcp__drawio__…`) and
permission rules don't change. The file is edited under Claude Code's own lock, so a running session never
overwrites the change. Project (`.mcp.json`) and local-scope servers are left alone; put one behind mcp-siesta with
`mcp-siesta add` and paste `mcp-siesta snippet NAME --client claude-code`. Channel plugins (Telegram, Discord,
Feishu) must stay online: `mcp-siesta channels --project DIR PLUGIN...` keeps them on in one project only.
</details>

<details>
<summary><b>Codex CLI</b>: <code>[mcp_servers.NAME]</code> tables in <code>~/.codex/config.toml</code></summary>

`mcp-siesta import --all --client codex`. `command`, `args`, `env`, `cwd` and `env_vars` move to mcp-siesta; every
other key (`startup_timeout_sec`, `tool_timeout_sec`, `enabled_tools`, ...) stays in the Codex entry. Servers
written inline (`mcp_servers.x = { ... }`) are skipped: give them their own table first. A server behind mcp-siesta
gets the daemon's environment, not Codex's reduced one.
</details>

<details>
<summary><b>Cursor</b>: <code>~/.cursor/mcp.json</code></summary>

`mcp-siesta import --all --client cursor`. Cursor's variables (`${env:NAME}`, `${userHome}`, `${workspaceFolder}`)
are filled in as Cursor does; a server that uses the workspace folder gets one copy per session. The command
changes, so Cursor may ask you to approve each server again (`cursor-agent mcp enable NAME` for the CLI).
</details>

<details>
<summary><b>Gemini CLI</b>: <code>~/.gemini/settings.json</code></summary>

`mcp-siesta import --all --client gemini`. Comments in the file are kept; `$VAR`, `${VAR}` and `${VAR:-default}`
are expanded as Gemini does. `timeout`, `trust`, `includeTools`, `excludeTools` stay with Gemini. Gemini runs
user-level servers only in folders you trust.
</details>

<details>
<summary><b>Claude Desktop</b>: <code>claude_desktop_config.json</code></summary>

`mcp-siesta import --all --client claude-desktop`, then quit and reopen Claude Desktop. Desktop extensions
(`.mcpb`) are not in that file and are not touched.
</details>

<details>
<summary><b>Pi</b>: an extension, since Pi has no MCP of its own</summary>

```sh
mkdir -p ~/.pi/agent/extensions
cp integrations/pi/mcp-siesta.ts ~/.pi/agent/extensions/    # Homebrew: $(brew --prefix)/share/mcp-siesta/
```

Tools are registered from mcp-siesta's cache as `mcp__<server>__<tool>`; `/siesta` lists them.
</details>

<details>
<summary><b>Any other client</b> (VS Code, Windsurf, Zed, Cline, ...)</summary>

```sh
mcp-siesta add NAME [--per-session] [--idle 600] -- COMMAND [ARGS...]
mcp-siesta snippet NAME          # the entry to paste into the client's config
```
</details>

Server settings (`idle`, `perSession`, `startupTimeout`) and every variable rule: [docs/clients.md](docs/clients.md).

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

| | mcp-siesta | [mcp-ondemand](https://github.com/elis132/mcp-ondemand) | proxy per server per session¹ | no gateway |
| --- | --- | --- | --- | --- |
| Cost per open session | ~1 MB per server (C shim) | 49 MB (Node proxy)² | one proxy per server³ | every server, running |
| Daemon | ~20 MB, once | 66 MB, once² | none | none |
| Copies of a server | one, shared (or one per session) | one, shared (or one per session) | one per session that uses it | one per session, always |
| One daemon for several clients | yes: Claude Code, Codex, Cursor, Gemini CLI, Claude Desktop, Pi | Claude Code and Codex, separate daemons by default² | n/a | n/a |
| Tool names and permission rules | unchanged (`mcp__drawio__…`) | renamed (`mcp__ondemand__drawio__…`)² | unchanged | n/a |
| Daemon killed mid-call | sessions reconnect in ~1 s; calls in flight told to retry; lists re-sent (tested) | not evaluated here | n/a | n/a |
| Memory limits per server | no | yes² | no | no |
| Windows | no | yes² | varies | yes |
| Servers from plugins | no | yes² | no | n/a |

¹ WEBGRS/mcp-lazy, vzaliva/mcp-hotswap, askmegit/mcp-snooze, aspirin106/Lazy-Loader, kitepon/mcp-lazy and
sean9658/mcp-lazy all wrap each server in its own lazy proxy inside each session (per their READMEs, 2026-11-28).
² From mcp-ondemand's README; its memory figures are from Windows 11 and Node 22.
³ About 7 MB per proxy in our Python reference implementation; a Go proxy such as mcp-snooze is lighter.

The memory columns in the tables above come from reference implementations of these two designs (`evals/ref_proxy.py`,
`evals/ondemand_ref.py`), not from the projects themselves; no third-party code was run. mcp-siesta's design follows
mcp-ondemand. Pick mcp-ondemand if you need Windows, memory limits or plugin servers.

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

## FAQ

**Do my tool names or permission rules change?** No. Each entry keeps its name, so tools stay `mcp__drawio__…` and
rules that mention them keep working. Only the entry's command changes, to the shim.

**Does anything leave my machine?** No. The daemon makes no network connections of its own and sends no telemetry;
it talks to your servers over stdio exactly as the client did. Its socket and files are readable only by you, and
environment values are never written to its cache. Remote (HTTP) servers are not touched: they stay with the client.

**What happens to sessions that are already open?** They keep the servers they started. New sessions use
mcp-siesta. Restart a session to move it over.

**Which servers should get one copy per session?** Servers that keep state that must not leak between sessions: a
browser (chrome-devtools, playwright), build or simulator defaults (XcodeBuildMCP), a current directory.
`mcp-siesta set NAME perSession=true`. Everything stateless is shared.

**A server was upgraded and its tools look stale.** Its next start re-syncs the cache and tells open sessions;
`mcp-siesta refresh NAME` does it right away.

**How do I see what it is doing?** `mcp-siesta status` (what runs, for how many sessions, how much memory, the last
error) and `~/.mcp-siesta/daemon.log`.

**How do I undo it or uninstall?** `mcp-siesta restore` puts every entry back byte for byte, then `mcp-siesta stop`.
Then `brew uninstall mcp-siesta` (or `uv tool uninstall mcp-siesta` / `pipx uninstall mcp-siesta`). Whole-file
backups of every config it changed stay in `~/.mcp-siesta/backups/` until you delete that folder.

**Why not just turn off the servers I rarely use?** Then they are not there when you need them. mcp-siesta keeps
every server listed in every session at the cost of a ~1 MB shim, and only the ones you call take memory.

**Windows?** Not supported (unix sockets, `fork`, process groups). mcp-ondemand runs on Windows.

**Is it free?** Yes, for individuals and at work: no account, nothing to pay. The code is open source under the
AGPL-3.0. To build mcp-siesta into a closed-source product or service, ask for a commercial licence
(song@entropinia.com).

## Credits

The design follows [mcp-ondemand](https://github.com/elis132/mcp-ondemand) by elis132 (MIT): a shared daemon that
answers from a cache, starts servers on first use, shares them, and stops them when idle. mcp-siesta is an
independent implementation; see [NOTICE](NOTICE).

## License

- **Code:** [GNU Affero General Public License v3.0](LICENSE). Use it, study it, change it and share it freely, at home
  and at work. If you distribute mcp-siesta or a modified version, or offer it to others as a network service, you
  must publish your complete source under the AGPL-3.0 as well, keep the copyright and licence notices, and keep the
  attribution line given in [NOTICE](NOTICE) in your product's documentation or about page (section 7(b)).
- **Commercial licence:** to build mcp-siesta into a closed-source product or service, or to use it without the
  AGPL's conditions, write to song@entropinia.com.
- **Contributions:** by sending a pull request you agree to the [Contributor License Agreement](CLA.md), so your
  contribution can be distributed under the AGPL-3.0 and under mcp-siesta's commercial licences.
- **Name:** forks and products built from the code use their own name.

Questions and reports: [issues](https://github.com/realAllenSong/mcp-siesta/issues) or song@entropinia.com.
