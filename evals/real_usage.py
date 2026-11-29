"""What mcp-siesta saves on this Mac right now, from the running daemon: for every server, how many session connections
use it, what one copy of it costs (measured by starting it once, as evals/memory.py does, or taken from a JSON file of
earlier measurements), and so what the same sessions would cost without the gateway (one copy per connection) against
what they cost with it (the daemon, ~1 MB per shim, and the copies running at this moment).

Only counts and sizes are printed: no paths, folders or session titles.

    python3 evals/real_usage.py [--sizes sizes.json] [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

SHIM_MB = 1.0  # measured in evals/headtohead.py: ~0.9-1.0 MB phys_footprint per shim


def status() -> dict:
    exe = shutil.which("mcp-siesta") or "mcp-siesta"
    return json.loads(subprocess.run([exe, "status", "--json"], capture_output=True, text=True, check=True).stdout)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sizes", help='JSON {"server": MB, ...} of one running copy (e.g. from evals/memory.py)')
    ap.add_argument("--json")
    a = ap.parse_args()
    st = status()
    sizes = json.loads(Path(a.sizes).read_text()) if a.sizes else {}
    per = st.get("sessions", {})
    running = {r["server"]: r.get("mb", 0) for r in st.get("servers", []) if r.get("state") == "running"}
    rows, direct, unknown = [], 0.0, []
    for server, n in sorted(per.items(), key=lambda kv: -kv[1]):
        base = server.split("@")[0]
        mb = sizes.get(server, sizes.get(base))
        if mb is None:
            unknown.append(server)
            continue
        rows.append({"server": server, "connections": n, "copy_mb": mb, "direct_mb": round(n * mb, 1)})
        direct += n * mb
    conns = sum(per.values())
    actual = st.get("daemon_mb", 0) + conns * SHIM_MB + sum(running.values())
    out = {"connections": conns, "clients": st.get("clients", {}), "servers": len(per), "direct_mb": round(direct),
           "with_siesta_mb": round(actual), "running_now": running, "rows": rows, "sizes_unknown": unknown}
    for r in rows:
        print(f"{r['server']:24} {r['connections']:3} connections x {r['copy_mb']:6.1f} MB = {r['direct_mb']:7.1f} MB")
    print(f"{conns} connections to {len(per)} servers: {direct / 1024:.1f} GB without the gateway, "
          f"{actual / 1024:.2f} GB with mcp-siesta ({len(running)} running now)"
          + (f"; no size for {', '.join(unknown)}" if unknown else ""))
    if a.json:
        Path(a.json).write_text(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
