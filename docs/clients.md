# Setting up each client

mcp-siesta works with any client that starts a local (stdio) MCP server from a command line: the client starts
`~/.mcp-siesta/bin/mcp-siesta-shim <key>` instead of the server. For the clients below, `mcp-siesta import`
makes that change for you, with a backup first, and `mcp-siesta restore` takes it back exactly.

```sh
mcp-siesta clients                        # what each client has, and what can move
mcp-siesta import --all --dry-run         # what would change
mcp-siesta import --all                   # every local server of every client found
mcp-siesta import drawio asmo --client codex   # or pick servers and clients
mcp-siesta restore                        # put everything back
```

What `import` does to a config file: it replaces the text of that one entry, nothing else. Other servers, settings,
comments, key order and formatting stay as they were, and `restore` puts the original text of the entry back byte
for byte. A whole-file copy goes to `~/.mcp-siesta/backups/<time>/<client>/` before every change. The entry keeps
its name, so tool names (`mcp__drawio__open_drawio_xml` and so on) and any permission rules that mention them do
not change.

If the same server (same command, arguments and environment) is in several clients, all of them point at one
daemon entry, and one running copy serves every session of every client. A server with the same name but a
different command gets its own key (`drawio@codex`).

Open sessions keep the servers they already started. New sessions use mcp-siesta.

| Client | Config file | Tested here (2026-11-28) |
| --- | --- | --- |
| Claude Code | `~/.claude.json` (user scope) | real `claude mcp list`: connected through the shim |
| Claude Desktop | `~/Library/Application Support/Claude/claude_desktop_config.json` | config only (GUI app) |
| Codex CLI | `~/.codex/config.toml` (`$CODEX_HOME`) | real `codex app-server`: listed the tools and called one |
| Cursor | `~/.cursor/mcp.json` | real `cursor-agent mcp list-tools`: listed the tools |
| Gemini CLI | `~/.gemini/settings.json` | real `gemini mcp list`: connected through the shim |
| Pi | none (Pi has no MCP) | real `pi --mode rpc` with the extension: listed the tools and called one |

All of those runs used an isolated `HOME` and sent no prompt to any model; `evals/clients_e2e.py` repeats them.

## Claude Code

User-scope servers (the top-level `mcpServers` in `~/.claude.json`) are moved. The file is edited under the same
`~/.claude.json.lock` directory lock that Claude Code takes when it saves the file, so a running session never
overwrites the change or the other way round. Project servers (`.mcp.json`) and local-scope servers (per project
inside `~/.claude.json`) are left alone; put one behind mcp-siesta by hand with `mcp-siesta add` and
`mcp-siesta snippet NAME --client claude-code`.

Variables: `${VAR}` and `${VAR:-default}` are expanded as Claude Code does (mcp-siesta's own `servers.json` uses the
same syntax, plus `${cwd}` for the session's folder). Every imported entry keeps its text; the daemon expands it by
the rules of the client it came from, so it means exactly what it meant there.

Channel plugins (Telegram, Discord, Feishu) must stay online, so they are not lazy candidates. `mcp-siesta channels
--project DIR PLUGIN...` turns them off everywhere except in one project (`restore` with no arguments undoes it).

## Claude Desktop

The `mcpServers` of `claude_desktop_config.json` (on Linux: `~/.config/Claude/claude_desktop_config.json`). Quit
and reopen Claude Desktop after `import` or `restore`. Desktop extensions (`.mcpb`) are not in that file and are not
touched. Claude Desktop does not expand variables, so a literal `${...}` in an entry stays literal.

## Codex CLI

Each `[mcp_servers.NAME]` table (with its sub-tables such as `[mcp_servers.NAME.env]`) is replaced by:

```toml
[mcp_servers.NAME]
command = "/Users/you/.mcp-siesta/bin/mcp-siesta-shim"
args = ["NAME"]
startup_timeout_sec = 20      # client-side settings stay with Codex
```

`command`, `args`, `env`, `cwd` and `env_vars` move to mcp-siesta (values exactly as written: Codex does not
expand variables, and neither does mcp-siesta for these entries); every other key (`startup_timeout_sec`,
`tool_timeout_sec`, `enabled_tools`, ...) stays in the Codex entry. Servers written inline
(`mcp_servers.x = { ... }`) are skipped: give them their own table first.

Environment: Codex starts servers with a reduced environment. Behind mcp-siesta a server gets the daemon's
environment instead (the environment of whichever session started the daemon, without session-specific variables
such as `CODEX_*` or `CLAUDE_CODE_SESSION_ID`), plus the entry's own `env`. The variables named in `env_vars` are
copied from the daemon's environment when they are set there.

## Cursor

`~/.cursor/mcp.json`. Entries keep their text, and the daemon fills in Cursor's variables as Cursor does:
`${env:NAME}` (empty when unset), `${userHome}`, `${pathSeparator}`, and `${workspaceFolder}` /
`${workspaceFolderBasename}` as the session's folder. A server that uses the workspace folder gets one copy per
session, started in that folder.

Cursor asks you to approve each MCP server once (`cursor-agent mcp enable NAME` for the CLI, a prompt in the
editor). The command changes with `import`, so it may ask again.

## Gemini CLI

`~/.gemini/settings.json`, comments and all. Entries keep their text, and the daemon expands `$VAR`, `${VAR}` and
`${VAR:-default}` as Gemini does: a variable that is not set stays as written. `timeout`, `trust`, `includeTools`, `excludeTools` and `description` stay with Gemini. Gemini only runs
user-level servers in folders you trust (`~/.gemini/trustedFolders.json`).

## Pi

Pi deliberately has no MCP support. `integrations/pi/mcp-siesta.ts` is a Pi extension that gives Pi the servers
behind mcp-siesta, sharing their running copies with your other clients:

```sh
mkdir -p ~/.pi/agent/extensions
cp integrations/pi/mcp-siesta.ts ~/.pi/agent/extensions/    # Homebrew: $(brew --prefix)/share/mcp-siesta/
```

Tools are registered from mcp-siesta's cache when Pi starts (nothing else starts), as `mcp__<server>__<tool>`. The
first call to a server's tool starts one shim for that server in that Pi session. `/siesta` lists them;
`/siesta call SERVER TOOL {"arg": 1}` calls one by hand. To give Pi only some servers, write
`~/.pi/agent/mcp-siesta.json`: `{"servers": ["drawio", "asmo"]}`.

## Any other client

```sh
mcp-siesta add NAME [--per-session] [--idle 600] -- COMMAND [ARGS...]
mcp-siesta snippet NAME
```

`add` registers the server and builds its cache; `snippet` prints the entry for each known client, and the same
command and arguments work in any client that runs stdio servers (VS Code, Windsurf, Zed, Cline, ...).

## Server settings

In `~/.mcp-siesta/servers.json`, or with `mcp-siesta set NAME key=value`:

| Setting | Default | Meaning |
| --- | --- | --- |
| `idle` | 600 | seconds without requests before the server is stopped; 0 = never |
| `perSession` | false | one copy per session, started in that session's folder (for servers that keep state) |
| `startupTimeout` | 120 | seconds to wait for the server's `initialize` answer |
| `disabled` | false | parked by `restore`; keeps its settings for a later `import` |

Mark a server `perSession` when it keeps state that must not leak between sessions: a browser (chrome-devtools,
playwright), build or simulator defaults (XcodeBuildMCP), a current directory. Stateless servers are shared.
