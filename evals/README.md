# Evals

No script here sends anything to a model. Stand-in servers are `fake_server.py` (holds N MB, takes S seconds to
start, has a stateful counter), so runs are reproducible on any machine.

| Script | What it measures |
| --- | --- |
| `headtohead.py` | Memory (idle, and with every server used once per session) and latency of K sessions under four designs: no gateway, one proxy per server per session (`ref_proxy.py`), an mcp-ondemand-style reference (`ondemand_ref.py`), and mcp-siesta. `--profile realistic` uses the sizes and start times of the author's 8 real servers. |
| `stability.py` | Concurrency (every session calling every server at once, answers checked per request), idle stop, server killed, daemon killed with sessions open, session close. |
| `clients_e2e.py` | Claude Code, Codex, Gemini CLI, Cursor and Pi run for real against mcp-siesta in an isolated HOME; one daemon serving two clients at once; restore exactness. Uses `codex_appserver.py` and `pi_rpc.py`. |
| `real_footprint.py` | What each of your real servers costs once started (reads `~/.mcp-siesta/servers.json`). |
| `parity.py` | Your real servers give the same handshake, lists and tool results directly and through mcp-siesta. |
| `chart.py` | Renders a head-to-head JSON as the README's SVG chart. |
| `memory.py` | Memory per process: `phys_footprint` on macOS (what Activity Monitor shows), `Pss` on Linux. |

## The reference arms are not the other projects

`ref_proxy.py` is a minimal Python implementation of the design the per-session lazy proxies share (WEBGRS/mcp-lazy,
vzaliva/mcp-hotswap, askmegit/mcp-snooze, aspirin106/Lazy-Loader, kitepon/mcp-lazy, sean9658/mcp-lazy): one wrapper
per server per session, each starting its own copy of the server on first use. A Go proxy such as mcp-snooze weighs
less than this Python one; the copies of the servers, which dominate, are the same.

`ondemand_ref.py` emulates the memory model of elis132/mcp-ondemand from its README (a 49 MB Node proxy per session,
a 66 MB daemon) with a Python process holding that much memory in front of the mcp-siesta daemon (started with
ballast to weigh 66 MB). Its memory is meaningful; its latency says nothing about mcp-ondemand.

None of the third-party code was downloaded or run.

## Extrapolated rows

Memory grows linearly with the number of sessions in every design measured. To keep the Mac usable, a combination
whose predicted footprint is above `--budget-gb` is not run; its value is extrapolated from the two largest measured
session counts of the same design and marked `"extrapolated"` in the JSON (hollow points on dashed lines in the
chart). Memory-heavy runs on the author's Mac went through the machine's shared memory queue
(`rosetta guard run --max-gb N`).

## Results

`results/` holds the JSON of every run quoted in the README, named by profile, platform and date.
`results/baseline-mcp-lazy/` holds the runs of the same code from before the rename (2026-11-28).
