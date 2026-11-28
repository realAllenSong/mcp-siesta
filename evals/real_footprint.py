"""What each of the user's real MCP servers costs once started: its original command (from ~/.mcp-lazy/servers.json)
is started directly, initialized, asked for tools/list, left 3 s to settle, and the phys_footprint of its whole process
tree is measured. No tool is called, no model is used. Combined with the head-to-head's wrapper costs this gives the
memory of N sessions on this machine with and without mcp-lazy.

    python3 real_footprint.py [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))
from headtohead import INIT, ps_table, tree  # noqa: E402
from parity import SERVERS, Client  # noqa: E402
from rosetta_core.guard import footprint  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    a = ap.parse_args()
    rows = []
    for name, spec in SERVERS.items():
        if spec.get("disabled") or "orig" not in spec:
            continue
        o = spec["orig"]
        t0 = time.perf_counter()
        c = Client([o["command"], *o.get("args", [])], env=o.get("env"))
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
