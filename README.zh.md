<h1 align="center">mcp-siesta</h1>

<p align="center">
  每个本地 MCP 服务器只留一份共享的、闲时休眠的副本，给所有 agent 会话用。<br/>
  Claude Code、Codex、Cursor、Gemini CLI、Claude Desktop 和 Pi 共用一个小守护进程。<br/>
  服务器名、工具名、权限规则都不变。一条命令即可还原。
</p>

<p align="center">
  <b>83 个 agent 会话连接、12 个本地 MCP 服务器：各自启动要 7.7 GB，经过 mcp-siesta 只要 0.10 GB。</b><br/>
  作者的 Mac，正常工作的一天，测量那一刻所有服务器都在休眠。对照实验（8 个会话 × 8 个服务器）：不用它 6.0 GB，<br/>
  空闲时 86 MB，每个会话把每个服务器都调用一遍也只要 3.9 GB。<a href="#能省多少">怎么测的</a>
</p>

<p align="center">
  <a href="README.md">English</a> · <a href="#安装">安装</a> · <a href="docs/clients.md">各客户端设置</a> · <a href="docs/how-it-works.md">工作原理</a> · <a href="evals/">评测</a> · <a href="CHANGELOG.md">更新日志</a>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-blue.svg" alt="AGPL-3.0 License" /></a>
  <img src="https://img.shields.io/badge/platform-macOS%20%7C%20Linux-brightgreen" alt="Platform: macOS and Linux" />
  <img src="https://img.shields.io/badge/python-3.9%2B%20stdlib%20only-informational" alt="Python 3.9+, standard library only" />
  <a href="https://github.com/realAllenSong/mcp-siesta/releases/latest"><img src="https://img.shields.io/github/v/release/realAllenSong/mcp-siesta?color=orange" alt="Latest release" /></a>
  <a href="https://github.com/realAllenSong/mcp-siesta/actions/workflows/ci.yml"><img src="https://github.com/realAllenSong/mcp-siesta/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
</p>

<p align="center">
  <img src="docs/assets/demo.gif" width="900" alt="8 个 agent 会话（Claude Code、Codex、Cursor、Gemini CLI、Pi）各自启动 8 个 MCP 服务器：64 个进程，6.0 GB。用 mcp-siesta 后，这些副本合并成每个服务器一份、共享、休眠中的副本，挂在一个守护进程后面：空闲时 86 MB。一个会话调用工具时，drawio 只启动一次，所有会话共用。" />
  <br/><sub>实测结果的动画说明（<a href="evals/">evals/</a>：8 个会话 × 8 个按真实大小模拟的服务器，M3 Max，握手后空闲）。源文件：<a href="promo/hero/hero.html">promo/hero/hero.html</a>。真实命令的终端录屏：<code>vhs promo/demo.tape</code>。</sub>
</p>

---

每个编程 agent 在会话打开时都会启动配置里的全部 MCP 服务器，并一直开到会话关闭。开八个 Claude Code 和 Codex
窗口、每个窗口八个服务器，就是 64 个服务器进程，其中大多数从来没被调用过。在作者的 Mac 上，这八个服务器每个会话要占
**758 MB**。

mcp-siesta 保留客户端配置里每个服务器的条目（名字不变），只把命令换成一个约 1 MB 的 shim。一个守护进程从缓存里回答握手和
工具列表；某个工具第一次真正被调用时才启动真实服务器；这一份副本由所有客户端的所有会话共用；空闲一段时间后再让它休眠。
它沿用了 [mcp-ondemand](https://github.com/elis132/mcp-ondemand) 的设计，可以替代它，也可以替代每个会话各套一层的懒加载代理
（mcp-lazy、mcp-hotswap、mcp-snooze），见[与其他工具比较](#与其他工具比较)。

## 能省多少

8 个服务器，在 M3 Max（36 GB）上实测。替身服务器的大小和作者的真实服务器一致：chrome-devtools 207 MB、MobileBuildMCP
244 MB（两者有状态，每个会话一份），以及 drawio 142、thundertalk 85、rosetta-memory 60、startup-os 12、pencil 6、
asmo 2 MB（共享）。内存为这些会话引起的所有进程的 `phys_footprint`。

| 打开的会话数 | 1 | 8 | 32 |
| --- | ---: | ---: | ---: |
| 不用网关 | 764 MB | 6.0 GB | 23.9 GB* |
| mcp-siesta，空闲（还没调用） | 28 MB | 86 MB | 282 MB |
| mcp-siesta，每个会话都调用了每个服务器 | 792 MB | 3.9 GB | 14.7 GB* |

<sub>* 由实测的 4 和 8 个会话外推（内存随会话数线性增长），为保证 Mac 可用没有实际运行。</sub>

<p align="center"><img src="docs/assets/memory-realistic.svg" width="900" alt="四种设计下内存随会话数的变化，空闲和全部使用两种情况下 mcp-siesta 都最低" /></p>

- **空闲会话每个服务器约 1 MB。** 这是 shim 的开销；守护进程另外只占一次约 20 MB。
- **新会话握手 9.5 毫秒。** 从缓存回答；不用网关要 717 毫秒，因为要先启动每个服务器。
- **别的会话已经启动的服务器，首次调用 1.3 毫秒。** 一份副本服务所有会话、所有客户端；每会话一个代理的设计里，每个会话都要
  等 606 毫秒启动自己的副本。（合成场景，16 个会话。）
- **最坏情况也省内存。** 每个会话都调用每个服务器时，这里仍省约 35%：剩下的主要是那两个每会话一份的服务器（每会话 451 MB）。
  只有共享服务器时，8 个会话是 333 MB 对 1.9 GB（见下方合成场景）。

<details>
<summary>全部数据：真实大小场景（上面 8 个服务器）</summary>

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

冷启动首次调用就是服务器本身的启动时间：chrome-devtools 要 4 秒，8 个服务器的中位数约 0.7 秒，各种设计都一样。这里 mcp-siesta
的“别的会话已启动的服务器”为 42.8 毫秒：测量时其余 7 个会话的 56 个调用同时发出，其中 14 个同时启动每会话副本。
</details>

<details>
<summary>全部数据：合成场景（8 个共享服务器，各 30 MB，启动 0.5 秒）</summary>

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

可靠性（`evals/stability.py`，16 个会话 × 8 个服务器）：
- **并发：** 3,200 个并发调用，没有一个错配或丢失，p99 为 6.4 毫秒。
- **空闲停止：** 空闲的服务器会被停掉，下次调用时重新启动。
- **服务器崩溃：** 被杀掉的服务器在下次调用时被替换。
- **守护进程崩溃：** 被杀掉的守护进程会被替换，32 个连接在 0.97 秒内全部恢复。当时正在进行的那个调用被告知重试；没有请求丢失，也没有遗留服务器进程。
- **会话关闭：** 关闭一个会话时，共享服务器继续运行，该会话自己的每会话副本随之停止。

5 项检查全部通过。

### 日常使用中

作者的 Mac，2026-11-29，在 Claude Code、Claude 桌面版和 Codex 里正常工作了几天之后：**83 个会话连接、12 个本地服务器**。
直接启动的话，每个连接各跑一份：**7.7 GB**。经过 mcp-siesta，同样这些会话只占 **0.10 GB**（守护进程加每个连接一个约 1 MB 的小程序），
因为那一刻没有一个服务器在运行：服务器在第一次被调用时才启动，闲置后自动停止。数字来自 `evals/real_usage.py`，
用守护进程的实时状态和每个服务器的实测大小算出（有一个服务器没实测过，没算进去）。

## 安装

```sh
# Homebrew
brew install realallensong/tap/mcp-siesta

# 或者直接从仓库装，用 uv 或 pipx（需要 C 编译器：Xcode Command Line Tools / build-essential）
uv tool install git+https://github.com/realAllenSong/mcp-siesta
pipx install git+https://github.com/realAllenSong/mcp-siesta
```

需要 Python 3.9 或更新版本，只用标准库；支持 macOS 和 Linux。已在 macOS（M3 Max）和 Linux（Debian、GCC 14、Python 3.12、arm64）上测试：
两边全部测试和 5 项稳定性检查都通过。

## 使用

```sh
mcp-siesta clients                   # 这台机器上有哪些客户端，哪些服务器可以接管
mcp-siesta import --all --dry-run    # 先看会改什么
mcp-siesta import --all              # 接管所有客户端的全部本地服务器（先备份）
mcp-siesta set chrome-devtools perSession=true   # 有状态的服务器每个会话一份
mcp-siesta status                    # 正在运行什么、服务多少会话、占多少内存
mcp-siesta restore                   # 把每个条目原样放回
```

新会话会走 mcp-siesta；已经打开的会话继续用自己启动的服务器，直到重启。各客户端的细节（变量写法、首次批准、哪些设置留在
客户端）见 [docs/clients.md](docs/clients.md)。

| 客户端 | `import` / `restore` | 本机端到端实测 |
| --- | --- | --- |
| Claude Code | `~/.claude.json` | `claude mcp list`：经 shim 连接成功 |
| Codex CLI | `~/.codex/config.toml` | `codex app-server`：列出工具并调用了一个 |
| Cursor | `~/.cursor/mcp.json` | `cursor-agent mcp list-tools`：列出了工具 |
| Gemini CLI | `~/.gemini/settings.json` | `gemini mcp list`：经 shim 连接成功 |
| Claude Desktop | `claude_desktop_config.json` | 只验证了配置（图形界面应用） |
| Pi | 扩展，[integrations/pi](integrations/pi/mcp-siesta.ts) | `pi --mode rpc`：列出工具并调用了一个 |
| 其他客户端 | `mcp-siesta add` + `snippet` | |

端到端测试都在隔离的 `HOME` 里进行，没有向任何模型发送提示（[evals/clients_e2e.py](evals/clients_e2e.py)）。一个 Codex 会话和
一个 Pi 会话同时打开时，同一个守护进程用同一份服务器副本服务两边：计数工具在 Codex 里返回 1，在 Pi 里返回 2。

### 各客户端

<details>
<summary><b>Claude Code</b>：<code>~/.claude.json</code> 里的用户级服务器</summary>

`mcp-siesta import --all --client claude-code`，然后开新会话。工具名（`mcp__drawio__…`）和权限规则都不变。改文件时会拿
Claude Code 自己的那把锁，所以正在运行的会话不会把改动覆盖掉。项目级（`.mcp.json`）和本地级服务器不动；想让它们也走
mcp-siesta，用 `mcp-siesta add` 注册，再把 `mcp-siesta snippet NAME --client claude-code` 的输出贴进去。频道插件（Telegram、
Discord、飞书）必须一直在线：`mcp-siesta channels --project DIR PLUGIN...` 让它们只在一个项目里开着。
</details>

<details>
<summary><b>Codex CLI</b>：<code>~/.codex/config.toml</code> 里的 <code>[mcp_servers.NAME]</code> 表</summary>

`mcp-siesta import --all --client codex`。`command`、`args`、`env`、`cwd`、`env_vars` 移到 mcp-siesta；其余键
（`startup_timeout_sec`、`tool_timeout_sec`、`enabled_tools` 等）留在 Codex 的条目里。写成行内表（`mcp_servers.x = { ... }`）
的服务器会跳过，先改成独立的表。走 mcp-siesta 的服务器用守护进程的环境变量，而不是 Codex 精简过的那套。
</details>

<details>
<summary><b>Cursor</b>：<code>~/.cursor/mcp.json</code></summary>

`mcp-siesta import --all --client cursor`。Cursor 的变量（`${env:NAME}`、`${userHome}`、`${workspaceFolder}`）按 Cursor 的规则
展开；用到工作区目录的服务器每个会话一份。命令变了，Cursor 可能会再请你批准一次（命令行版用 `cursor-agent mcp enable NAME`）。
</details>

<details>
<summary><b>Gemini CLI</b>：<code>~/.gemini/settings.json</code></summary>

`mcp-siesta import --all --client gemini`。文件里的注释会保留；`$VAR`、`${VAR}`、`${VAR:-default}` 按 Gemini 的规则展开。
`timeout`、`trust`、`includeTools`、`excludeTools` 留在 Gemini。Gemini 只在你信任的文件夹里运行用户级服务器。
</details>

<details>
<summary><b>Claude Desktop</b>：<code>claude_desktop_config.json</code></summary>

`mcp-siesta import --all --client claude-desktop`，然后退出并重新打开 Claude Desktop。桌面扩展（`.mcpb`）不在这个文件里，不会被改动。
</details>

<details>
<summary><b>Pi</b>：Pi 本身不支持 MCP，用一个扩展</summary>

```sh
mkdir -p ~/.pi/agent/extensions
cp integrations/pi/mcp-siesta.ts ~/.pi/agent/extensions/    # Homebrew 安装的在 $(brew --prefix)/share/mcp-siesta/
```

工具从 mcp-siesta 的缓存注册，名字是 `mcp__<server>__<tool>`；`/siesta` 列出它们。
</details>

<details>
<summary><b>其他客户端</b>（VS Code、Windsurf、Zed、Cline 等）</summary>

```sh
mcp-siesta add NAME [--per-session] [--idle 600] -- COMMAND [ARGS...]
mcp-siesta snippet NAME          # 打印要贴进客户端配置的条目
```
</details>

服务器设置（`idle`、`perSession`、`startupTimeout`）和每个客户端的变量规则见 [docs/clients.md](docs/clients.md)。

## 代价

- **第一次调用要等服务器启动。** 不用 mcp-siesta 时这段等待发生在会话打开时；用了以后，第一个需要休眠中服务器的工具调用
  会等它启动（等多久取决于服务器本身：这里 chrome-devtools 要 4 秒，小服务器 0.01 秒）。之后其他会话用到的都是已经热着的副本。
- **会话共用一份副本。** 这正是目的，但对保存会话状态的服务器不合适：浏览器、构建或模拟器默认值、当前目录。这类服务器设
  `perSession: true`（每个会话一份，在该会话的目录里启动）。共享服务器在它配置的目录或你的主目录里启动，而不是会话的项目目录。
- **只有一个守护进程。** 它被杀掉时，每个 shim 会启动新的并在约一秒内重连；当时正在进行中的请求会立刻收到一个错误，说明它
  可能执行过也可能没有（工具列表这类只读请求会自动重发）。不会卡到超时，但某次工具调用可能失败一次。
- **只有一套环境变量。** 共享服务器使用启动守护进程的那个会话的环境（去掉只属于单个会话的变量），再加上它自己的 `env`。
  Codex 给服务器的精简环境在这里不适用。
- **列表来自缓存。** 服务器的工具变了（升级后），下次启动时会重新同步缓存并通知已打开的会话（`list_changed`）；
  `mcp-siesta refresh` 可以提前做这件事。
- **暂不支持：** Windows、按服务器的内存上限、导入插件自带的服务器。这三项 mcp-ondemand 都有。

## 与其他工具比较

| | mcp-siesta | [mcp-ondemand](https://github.com/elis132/mcp-ondemand) | 每会话每服务器一个代理¹ | 不用网关 |
| --- | --- | --- | --- | --- |
| 每个打开的会话 | 每个服务器约 1 MB（C shim） | 49 MB（Node 代理）² | 每个服务器一个代理³ | 所有服务器都在运行 |
| 守护进程 | 约 20 MB，只一份 | 66 MB，只一份² | 无 | 无 |
| 服务器副本 | 一份共享（或每会话一份） | 一份共享（或每会话一份） | 每个用到它的会话一份 | 每会话一份，始终运行 |
| 多个客户端共用一个守护进程 | 是：Claude Code、Codex、Cursor、Gemini CLI、Claude Desktop、Pi | Claude Code 和 Codex，默认各自一个守护进程² | 不适用 | 不适用 |
| 工具名和权限规则 | 不变（`mcp__drawio__…`） | 改名（`mcp__ondemand__drawio__…`）² | 不变 | 不适用 |
| 调用中守护进程被杀 | 会话约 1 秒内重连；进行中的调用被告知重试；列表请求自动重发（已测） | 本文未评测 | 不适用 | 不适用 |
| 按服务器的内存上限 | 无 | 有² | 无 | 无 |
| Windows | 不支持 | 支持² | 视项目而定 | 支持 |
| 插件自带的服务器 | 不支持 | 支持² | 不支持 | 不适用 |

¹ WEBGRS/mcp-lazy、vzaliva/mcp-hotswap、askmegit/mcp-snooze、aspirin106/Lazy-Loader、kitepon/mcp-lazy、sean9658/mcp-lazy 都在每个会话里给每个服务器套一个懒启动代理（据其 README，2026-11-28）。
² 来自 mcp-ondemand 的 README；其内存数据测于 Windows 11 和 Node 22。
³ 我们的 Python 参考实现每个代理约 7 MB；mcp-snooze 这类 Go 代理更轻。

上面表格里这两种设计的内存来自参考实现（`evals/ref_proxy.py`、`evals/ondemand_ref.py`），不是这些项目本身；没有运行任何第三方代码。
mcp-siesta 的设计参考了 mcp-ondemand；需要 Windows、内存上限或插件服务器时，选 mcp-ondemand。

## 工作原理

```
Claude Code 会话 ─ shim drawio ─┐                       ┌── drawio      一份，共享，首次使用时启动
Codex 会话 ─────── shim drawio ─┼── mcp-siesta 守护进程 ─┼── chrome      每个会话一份（perSession）
Gemini / Cursor / Pi ─ shim ... ┘   （每个用户一个）     └── thundertalk 休眠，被调用才启动
```

shim（C 写的，约 1 MB）在客户端和守护进程的 unix socket 之间转发 JSON-RPC，没有守护进程时负责启动，守护进程重启时自动重连。
守护进程（只用 Python 标准库）从缓存回答 `initialize` 和各种列表，按需启动服务器，为每个会话重映射请求 id 和进度 token，
服务器空闲 `idle` 秒后停掉它的整棵进程树。修改配置时只替换那一个条目的文本，其余一个字节都不动，所以 `restore` 能原样还原。
详见 [docs/how-it-works.md](docs/how-it-works.md)。

## 评测

上面所有数字都来自 [evals/](evals/) 里的脚本，原始 JSON 在 [evals/results/](evals/results/)。

| 脚本 | 检查什么 |
| --- | --- |
| `headtohead.py` | 四种设计下 K 个会话的内存和延迟，可用合成或真实大小的服务器 |
| `stability.py` | 并发、空闲停止、服务器崩溃、守护进程崩溃、会话关闭 |
| `clients_e2e.py` | 在隔离 HOME 里端到端跑真实客户端 |
| `real_footprint.py` | 你自己的服务器启动后占多少内存 |
| `parity.py` | 你的真实服务器直连和经过 mcp-siesta 的回答是否一致 |

测试：`python -m pytest`（隔离 HOME，不会碰你的配置）。`scripts/ci-local.sh` 运行和 CI 相同的步骤。

## 常见问题

**工具名和权限规则会变吗？** 不会。每个条目保留原来的名字，工具还是 `mcp__drawio__…`，提到它们的权限规则照常生效。只有条目里的
命令换成了 shim。

**会有数据离开我的电脑吗？** 不会。守护进程自己不发起任何网络连接，也没有遥测；它和服务器之间走 stdio，跟客户端原来一样。
socket 和运行文件只有你自己能读，环境变量的值从不写进缓存。远程（HTTP）服务器不动，留在客户端里。

**已经打开的会话怎么办？** 继续用自己启动的服务器。新会话走 mcp-siesta。重启会话就切过来了。

**哪些服务器应该每个会话一份？** 有状态、不能在会话之间串的：浏览器（chrome-devtools、playwright）、构建或模拟器的默认设置
（XcodeBuildMCP）、当前目录。用 `mcp-siesta set NAME perSession=true`。无状态的都共享。

**服务器升级后工具列表看起来是旧的。** 它下次启动时会重新同步缓存并通知打开的会话；`mcp-siesta refresh NAME` 可以马上同步。

**怎么看它在做什么？** `mcp-siesta status`（运行什么、服务多少会话、占多少内存、最近的错误），以及 `~/.mcp-siesta/daemon.log`。

**怎么还原或卸载？** `mcp-siesta restore` 把每个条目逐字节放回，再 `mcp-siesta stop`。然后 `brew uninstall mcp-siesta`
（或 `uv tool uninstall mcp-siesta` / `pipx uninstall mcp-siesta`）。改过的每个配置文件的整份备份留在 `~/.mcp-siesta/backups/`，
直到你删掉这个文件夹。

**为什么不干脆关掉不常用的服务器？** 那样要用时它就不在了。mcp-siesta 让每个会话都能看到全部服务器，代价是每个约 1 MB 的 shim，
只有真正被调用的才占内存。

**支持 Windows 吗？** 不支持（依赖 unix socket、`fork` 和进程组）。mcp-ondemand 支持 Windows。

**收费吗？** 个人和在工作中使用都免费，不用注册账号。代码以 AGPL-3.0 开源。想把 mcp-siesta 放进闭源的产品或服务，请联系
song@entropinia.com 获取商业许可。

## 致谢

设计参考了 elis132 的 [mcp-ondemand](https://github.com/elis132/mcp-ondemand)（MIT）：共享守护进程从缓存回答、首次使用时启动服务器、
多会话共享、空闲时停止。mcp-siesta 是独立实现，见 [NOTICE](NOTICE)。

## 许可证

- **代码：** [GNU Affero 通用公共许可证 v3.0](LICENSE)。个人和工作中都可以自由使用、研究、修改和分享。如果你分发 mcp-siesta 或修改版，
  或把它作为网络服务提供给别人，就必须以 AGPL-3.0 公开完整源代码，保留版权和许可声明，并在产品文档或"关于"页面保留
  [NOTICE](NOTICE) 里写明的署名（许可证第 7(b) 条）。
- **商业许可：** 想把 mcp-siesta 放进闭源产品或服务，或不受 AGPL 条件约束地使用，请写信到 song@entropinia.com。
- **贡献：** 提交 pull request 即表示你同意[贡献者许可协议](CLA.md)，你的贡献可以按 AGPL-3.0 和 mcp-siesta 的商业许可分发。
- **名称：** 基于本代码的分支和产品请使用自己的名字。

问题和反馈：[issues](https://github.com/realAllenSong/mcp-siesta/issues) 或 song@entropinia.com。
