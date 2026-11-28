"""What each of your real MCP servers costs once started: its original command (from mcp-siesta's servers.json, or
any servers.json given with --servers) is started directly, initialized, asked for tools/list, left 3 s to settle,
and the memory of its whole process tree is measured (memory.py: phys_footprint on macOS, Pss on Linux). No tool is
called, no model is used. Feed the sizes to headtohead.py to see what N sessions cost with and without mcp-siesta.

    python3 real_footprint.py [--servers ~/.mcp-siesta/servers.json] [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tests"))
sys.path.insert(0, str(HERE))
from mcpclient import INIT, MCP as Client  # noqa: E402
from memory import footprint, ps_table, tree  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--servers", default=os.path.join(os.environ.get("MCP_SIESTA_HOME") or
                                                      os.path.expanduser("~/.mcp-siesta"), "servers.json"))
    ap.add_argument("--json")
    a = ap.parse_args()
    servers = json.load(open(os.path.expanduser(a.servers)))
    rows = []
    for name, spec in servers.items():
        if spec.get("disabled"):
            continue
        o = spec.get("orig") or spec  # the legacy mcp-lazy file kept the original entry under "orig"
        if not o.get("command"):
            continue
        t0 = time.perf_counter()
        c = Client([os.path.expanduser(o["command"]), *o.get("args", [])], env={**os.environ, **(o.get("env") or {})})
        r, _ = c.call("initialize", INIT, timeout=120)
        c.notify("notifications/initialized")
        c.call("tools/list", {}, timeout=60)
        ready = time.perf_counter() - t0
        time.sleep(3)
        pids = tree({c.p.pid}, ps_table())
        mb = sum(footprint(p) or 0 for p in pids) / 2**20
        c.close()
        rows.append({"server": name, "mb": round(mb, 1), "processes": len(pids), "start_s": round(ready, 2),
                     "perSession": bool(spec.get("perSession")), "ok": "result" in r})
        print(f"{name:16} {mb:7.1f} MB  {len(pids)} processes  ready in {ready:.2f} s"
              f"{'  (per-session)' if spec.get('perSession') else ''}", flush=True)
    print(f"total {sum(r['mb'] for r in rows):.0f} MB per session when every server starts with the session")
    if a.json:
        Path(a.json).write_text(json.dumps({"date": time.strftime("%Y-%m-%d"), "servers": rows}, indent=1))


if __name__ == "__main__":
    main()
