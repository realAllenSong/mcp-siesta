# Changelog

What each mcp-siesta release added, fixed and measured. The same notes are on each
[GitHub release](https://github.com/realAllenSong/mcp-siesta/releases).

## 0.1.1 (2026-12-25)

- **Help never runs a command.** `mcp-siesta <command> --help` (or `-h`) prints the help. Before, `restore --help`
  restored every client and `restart --help` restarted the daemon.
- **A mistyped option stops the command** with an error, and nothing is changed.

## 0.1.0 (2026-11-29)

First public release, grown out of the `mcp-lazy` skill in the author's Rosetta toolkit.

- **One daemon for every client.** Claude Code, Claude Desktop, Codex CLI, Cursor and Gemini CLI (`import` /
  `restore`), Pi (extension), anything else by hand (`add` / `snippet`). A Codex session and a Pi session open at
  once were served by one server copy (a counter tool returned 1 in Codex, 2 in Pi).
- **Config edits you can undo exactly.** `import` replaces the text of one entry and nothing else (comments, key
  order, CRLF, Codex sub-tables spread over the file are kept); every edit is verified before writing, a whole-file
  backup is taken first, and `restore` puts the original text back byte for byte. Claude Code's file is edited under
  Claude Code's own lock. Variables are expanded by each client's own rules.
- **Memory, measured** (M3 Max, 8 servers sized like the author's real ones, `phys_footprint`): 764 MB per session
  without a gateway; 28 MB idle for one session, 86 MB for 8, 282 MB for 32; with every server called in every
  session, 3.9 GB instead of 6.0 GB at 8 sessions. An mcp-ondemand-style reference used 454 MB idle at 8 sessions,
  a proxy per server per session 425 MB.
- **Latency, measured:** a new session's handshake takes 9.5 ms from the cache (717 ms when every server starts
  first); a server another session already started answers its first call in 1.3 ms (606 ms with one proxy per
  session; synthetic profile, 16 sessions). The process-tree snapshot moved to a worker thread, so a cold first call
  is within ~10 ms of a plain proxy, and known servers answer the waiting call before their lists are re-checked
  (~150 ms faster).
- **Stability, 5 of 5 checks** at 16 sessions × 8 servers: 3,200 concurrent calls with none wrong or missing (p99
  6.4 ms); idle stop and restart; a killed server replaced on the next call; a killed daemon replaced with all 32
  connections back in 0.97 s and nothing lost; closing a session keeps shared servers and stops its own copies.
- **In daily use** on the author's Mac: 83 session connections to 12 servers, 7.7 GB if each started its own copy,
  0.10 GB behind mcp-siesta (`evals/real_usage.py`).
- Linux support (`/proc`), and a socket fallback for long home paths. Tested on Debian (GCC 14, Python 3.12, arm64):
  39 tests and 5/5 stability checks pass; the shim builds warning-free under GCC's `-Werror` (socket path copied
  with an explicit length check).
- `clients`, `add`, `snippet`, `set`, `refresh`, `channels` and `migrate-mcp-lazy` commands; plainer `status`.
- The shim waits for answers still due when its input ends (`printf ... | mcp-siesta-shim NAME` works), never
  re-sends a tool call after a partial write, and matches answers to ids by value.
- **Licence:** GNU AGPL v3 with an attribution term (NOTICE), a Contributor License Agreement (CLA.md), and
  commercial licences for closed-source use (song@entropinia.com).
- Evals: realistic server sizes, up to 32 sessions, an mcp-ondemand-style reference arm, real clients end to end in
  an isolated HOME (`evals/`).
