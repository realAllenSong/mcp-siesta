# mcp-siesta launch plan

Prepared 2026-11-29. Public since 2026-11-29 (v0.1.0 released, CI green, Homebrew tap live). Nothing in sections 2-3
has been posted or submitted yet; each is the maintainer's decision. (This file can stay in the public repo or be deleted before going public.)

## 0. Go / no-go

- [x] Read README.md and README.zh.md on GitHub (the hero GIF, the headline numbers, the FAQ).
- [x] Read the v0.1.0 release draft (Releases → Drafts).
- [x] Licence: AGPL-3.0 + CLA + commercial option (decided 2026-11-29, like ThunderTalk).
- [x] Make public: `gh repo edit realAllenSong/mcp-siesta --visibility public --accept-visibility-change-consequences`

## 1. Right after going public

- [x] CI: `gh workflow enable ci -R realAllenSong/mcp-siesta`, then `gh workflow run ci -R realAllenSong/mcp-siesta`
      and confirm all three jobs (Ubuntu 3.9, Ubuntu 3.13, macOS 3.13) pass. Public repos run Actions for free.
- [x] Tag and publish: `git tag v0.1.0 && git push origin v0.1.0`, set the date in CHANGELOG.md, then
      `gh release edit v0.1.0 --draft=false --tag v0.1.0`.
- [x] Homebrew: `curl -sL https://github.com/realAllenSong/mcp-siesta/archive/refs/tags/v0.1.0.tar.gz | shasum -a 256`,
      put it in `packaging/homebrew/mcp-siesta.rb`, copy that file to `Formula/mcp-siesta.rb` in
      `realAllenSong/homebrew-tap`, add a line to the tap README, push. Then in a clean shell:
      `brew install realallensong/tap/mcp-siesta && brew test realallensong/tap/mcp-siesta`.
- [ ] Settings → General → Social preview: upload `docs/assets/social-preview.png` (1280×640, rendered from `promo/social-preview.html`; `gh` cannot set it).
- [x] Discussions on (`gh repo edit --enable-discussions`). [ ] A short welcome post.
- [ ] Seed issues from real gaps (labels `help wanted` / `good first issue`): Windows support; per-server memory
      limits; importing servers that come from Claude Code plugins.
- [ ] Baseline: stars, views, clones (`gh api repos/realAllenSong/mcp-siesta/traffic/views`), date it.

## 2. Lists and directories

mcp-siesta is a gateway in front of MCP servers, not an MCP server itself, so server registries (the official MCP
Registry, Smithery) don't fit. These do:

| Where | How | Notes |
| --- | --- | --- |
| [punkpeye/awesome-mcp-servers](https://github.com/punkpeye/awesome-mcp-servers) (98k★, merges daily) | PR, section **🔗 Aggregators** (alphabetical by `owner/repo`, so after `mcpqueen/mcpqueen`) | Requires a **Glama listing backlink** in the README (badge) before the PR, noted in the PR description. Steps: add the repo on glama.ai/mcp/servers → put its badge under the README badges → open the PR. Entry below. |
| [Glama](https://glama.ai/mcp/servers) | Add server (GitHub sign-in) | Needed for the list above anyway. |
| [hesreallyhim/awesome-claude-code](https://github.com/hesreallyhim/awesome-claude-code) (59k★) | **Web issue form only** (no PRs, no `gh`) | Rule: repo ≥ 14 days old with ongoing commits, or ≥ 100 stars. First commit 2026-11-28 → earliest **2026-12-12**. One resource at a time. |
| [punkpeye/awesome-mcp-devtools](https://github.com/punkpeye/awesome-mcp-devtools) | PR | Last merge 2026-08: slow; optional. |
| [mcp.so](https://mcp.so), [PulseMCP](https://www.pulsemcp.com) | Submit forms | Directories with a "clients/tools" side; low effort. |
| [HelloGitHub](https://github.com/521xueweihan/HelloGitHub/issues) | Issue (中文) | Monthly; slow reply. |
| [ruanyf/weekly](https://github.com/ruanyf/weekly/issues) | Issue (中文) | Slow reply. |

awesome-mcp-servers entry (one line):

```markdown
- [realAllenSong/mcp-siesta](https://github.com/realAllenSong/mcp-siesta) [![realAllenSong/mcp-siesta MCP server](https://glama.ai/mcp/servers/realAllenSong/mcp-siesta/badges/score.svg)](https://glama.ai/mcp/servers/realAllenSong/mcp-siesta) 🐍 🏠 🍎 🐧 - One shared, lazily started copy of each local MCP server for every Claude Code, Codex, Cursor, Gemini CLI and Claude Desktop session; idle sessions cost ~1 MB per server, tool names unchanged.
```

(The Glama badge URL is the usual pattern; copy the exact one Glama shows after listing.)

## 3. Posts (drafts; the maintainer posts, or names one for Claude to post)

Order: X with the GIF as MP4 first; Show HN the same day (US morning); r/ClaudeAI and r/mcp the next day; Chinese
channels after that. Test conditions go in the small print, not the headline.

### X (EN, 276 weighted chars with the link counted as 23; attach `docs/assets/demo.gif` converted to MP4)

```
Every Claude Code / Codex / Cursor session starts every MCP server you configured, and keeps it running.

mcp-siesta: one shared copy of each server, started on the first tool call, asleep when idle.

My Mac: 83 session connections, 7.7 GB → 0.10 GB.

github.com/realAllenSong/mcp-siesta
```

### Show HN

Title (77 chars): `Show HN: Mcp-siesta – one shared, sleeping copy of each MCP server for agents`

First comment:

```
Coding agents (Claude Code, Codex, Cursor, Gemini CLI) start every configured MCP server when a session opens. With
eight windows and eight servers each that is 64 processes, most never called; on my Mac those servers cost 758 MB
per session.

mcp-siesta keeps each entry in the client's config (same name, so tool names and permission rules don't change) but
points it at a ~1 MB C shim. One daemon answers the handshake and tool lists from a cache, starts the real server on
the first tool call, shares it with every session of every client, and stops it when idle. Servers that keep state
(a browser, a simulator) get one copy per session instead.

Measured on an M3 Max with 8 servers sized like real ones: 6.0 GB at 8 sessions without it, 86 MB idle with it,
3.9 GB if every server is called in every session. The handshake drops from 717 ms to 9.5 ms. The scripts and raw
JSON are in evals/, including reference implementations of the per-session-proxy and mcp-ondemand designs.

What you give up: the first call to a sleeping server waits for it to start, and a shared server runs with one
environment. It follows mcp-ondemand's design (credited); pick that one if you need Windows or memory limits.

`mcp-siesta import --all` moves every local server of every client (backups first), `mcp-siesta restore` puts
the config text back byte for byte. AGPL-3.0, Python standard library + a small C shim, macOS and Linux.
```

### Reddit r/ClaudeAI (flair: Built with Claude / Productivity) and r/mcp

Title: `Every Claude Code session starts its own copy of every MCP server. mcp-siesta shares one sleeping copy instead`

```
If you run several Claude Code (or Codex/Cursor/Gemini CLI) sessions, each one starts every MCP server in your
config and keeps it alive. On my Mac that was 758 MB per session for 8 servers.

mcp-siesta replaces each server's command with a ~1 MB shim. A single daemon answers the handshake from a cache,
starts a server only when a tool is actually called, shares that one copy across all sessions and clients, and
stops it after 10 idle minutes.

- 8 sessions × 8 servers: 6.0 GB → 86 MB idle, 3.9 GB with everything called
- tool names and permission rules unchanged (mcp__drawio__… stays mcp__drawio__…)
- `mcp-siesta restore` puts your config back exactly
- Claude Code, Codex, Cursor, Gemini CLI, Claude Desktop, Pi

Trade-off: the first call to a sleeping server waits for it to start (0.01–4 s depending on the server).
Benchmarks and raw data in the repo: github.com/realAllenSong/mcp-siesta
```

### V2EX（分享创造）/ 即刻

标题：`mcp-siesta：所有 agent 会话共用一份 MCP 服务器，不用时自动休眠`

```
Claude Code、Codex、Cursor、Gemini CLI 每开一个会话，都会把配置里的 MCP 服务器全部启动一遍，一直开到会话关闭。
开 8 个窗口、每个 8 个服务器，就是 64 个进程，大多数从来没被调用过。

mcp-siesta 把每个服务器的命令换成一个约 1 MB 的 shim：握手和工具列表从缓存回答，第一次真正调用工具时才启动服务器，
所有会话、所有客户端共用这一份，闲置后自动停掉。工具名和权限规则都不变，`mcp-siesta restore` 一条命令逐字节还原配置。

实测（M3 Max，8 个按真实大小模拟的服务器）：8 个会话不用它 6.0 GB，用它空闲时 86 MB，每个服务器都调用一遍也只要 3.9 GB。
作者自己日常：83 个会话连接、12 个服务器，7.7 GB → 0.10 GB。

代价：休眠中的服务器第一次调用要等它启动（0.01–4 秒）。设计参考 mcp-ondemand，需要 Windows 请用它。
AGPL-3.0，macOS / Linux。github.com/realAllenSong/mcp-siesta
```

### 小红书（图：GIF 前后两帧截图 + 一张表）

标题：`同时开好几个 Claude Code？MCP 吃掉的内存可以省下来`

```
每个 Claude Code / Codex 会话都会把你配置的 MCP 服务器全部启动一份。
开得越多，内存越紧。

mcp-siesta：
① 所有会话共用一份服务器
② 第一次调用才启动，闲了自动休眠
③ 工具名不变，一条命令还原

实测 8 个会话：6.0 GB → 86 MB（空闲时）
开源免费，GitHub 搜 mcp-siesta

#ClaudeCode #MCP #AI编程 #开发者工具
```

## 4. Follow-up (weekly for a month)

- `gh api repos/realAllenSong/mcp-siesta/traffic/views` and `/traffic/popular/referrers`, stars, Homebrew installs.
- Every PR and issue on other repos: answer maintainers; resolve conflicts by merging upstream into the branch.
- Record what each channel brought in the project's memory.
