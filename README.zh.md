<h1 align="center">mcp-siesta</h1>

<p align="center">
  每个本地 MCP 服务器只留一份共享的、闲时休眠的副本，给所有 agent 会话用。<br/>
  Claude Code、Codex、Cursor、Gemini CLI、Claude Desktop 和 Pi 共用一个小守护进程。<br/>
  服务器名、工具名、权限规则都不变。一条命令即可还原。
</p>

<p align="center">
  <a href="README.md">English</a> · <a href="docs/clients.md">各客户端设置</a> · <a href="docs/how-it-works.md">工作原理</a> · <a href="evals/">评测</a>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/platform-macOS%20%7C%20Linux-brightgreen" alt="Platform: macOS and Linux" />
  <img src="https://img.shields.io/badge/python-3.9%2B%20stdlib%20only-informational" alt="Python 3.9+, standard library only" />
</p>

---

每个编程 agent 在会话打开时都会启动配置里的全部 MCP 服务器，并一直开到会话关闭。开八个 Claude Code 和 Codex
窗口、每个窗口八个服务器，就是 64 个服务器进程，其中大多数从来没被调用过。在作者的 Mac 上，这八个服务器每个会话要占
**758 MB**。

mcp-siesta 保留客户端配置里每个服务器的条目（名字不变），只把命令换成一个约 1 MB 的 shim。一个守护进程从缓存里回答握手和
工具列表；某个工具第一次真正被调用时才启动真实服务器；这一份副本由所有客户端的所有会话共用；空闲一段时间后再让它休眠。

<!-- NUMBERS -->

## 安装

```sh
# Homebrew（发布到 tap 之后）
brew install realallensong/tap/mcp-siesta

# 或者直接从仓库装，用 uv 或 pipx（需要 C 编译器：Xcode Command Line Tools / build-essential）
uv tool install git+https://github.com/realAllenSong/mcp-siesta
pipx install git+https://github.com/realAllenSong/mcp-siesta
```

需要 Python 3.9 或更新版本，只用标准库；支持 macOS 和 Linux。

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

<!-- COMPARISON -->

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

## 致谢

设计参考了 elis132 的 [mcp-ondemand](https://github.com/elis132/mcp-ondemand)（MIT）：共享守护进程从缓存回答、首次使用时启动服务器、
多会话共享、空闲时停止。mcp-siesta 是独立实现，见 [NOTICE](NOTICE)。

## 许可证

[MIT](LICENSE)。问题和反馈：[issues](https://github.com/realAllenSong/mcp-siesta/issues) 或 song@entropinia.com。
