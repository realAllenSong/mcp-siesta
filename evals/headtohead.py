"""Head-to-head: what K agent sessions, each connected to S MCP servers, cost in memory and latency under

  direct        every session starts every server itself (what Claude Code does without a gateway)
  per-session   one lazy proxy per server per session, each starting its own copy of the server on first use: the
                architecture of every open-source alternative found (2026-11-28; see ref_proxy.py)
  mcp-lazy      Rosetta's gateway: a ~0.5 MB C shim per server per session, one daemon, ONE copy of each server
                shared by all sessions
  mcp-lazy/ps   the same gateway with every server marked perSession (each session gets its own copy, as needed
                for servers with per-session state such as a browser)

Servers are stand-ins (fake_server.py: MB of memory, START_S to come up, a stateful counter) so the numbers are
reproducible; parity.py covers the real servers. Measured: phys_footprint of every process involved, idle (after
the handshake and tools/list) and awake (after one tool call per server per session); handshake and first-call
latency; whether sessions share server state. No model is called.

    python3 headtohead.py [--sessions 1,2,4,8] [--servers 4] [--mb 80] [--start-s 0.5] [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(HERE))
from parity import Client  # noqa: E402
from rosetta_core.guard import footprint  # noqa: E402

LAZY_PY = REPO / "library/core/mcp-lazy/scripts/mcp_lazy.py"
SHIM_SRC = REPO / "library/core/mcp-lazy/scripts/shim.c"
PY = sys.executable
INIT = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "h2h", "version": "1"}}


def ps_table() -> dict[int, tuple[int, str]]:
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True).stdout
    t = {}
    for ln in out.splitlines():
        parts = ln.split(None, 2)
        if len(parts) >= 2:
            t[int(parts[0])] = (int(parts[1]), parts[2] if len(parts) > 2 else "")
    return t


def tree(roots: set[int], t: dict) -> set[int]:
    got, frontier = set(roots), set(roots)
    while frontier:
        frontier = {p for p, (pp, _) in t.items() if pp in frontier and p not in got}
        got |= frontier
    return {p for p in got if p in t}


def is_server(cmd: str) -> bool:
    parts = cmd.split()
    return len(parts) > 1 and parts[1].endswith("fake_server.py")


def measure(clients: list[Client], daemon: int | None) -> dict:
    t = ps_table()
    roots = {c.p.pid for c in clients} | ({daemon} if daemon else set())
    pids = tree(roots, t)
    fp = {p: footprint(p) or 0 for p in pids}
    servers = [p for p in pids if is_server(t[p][1])]
    wrappers = [p for p in pids if p not in servers]
    return {"total_mb": round(sum(fp.values()) / 2**20, 1), "processes": len(pids),
            "server_copies": len(servers), "servers_mb": round(sum(fp[p] for p in servers) / 2**20, 1),
            "wrappers_mb": round(sum(fp[p] for p in wrappers) / 2**20, 1)}


class Arm:
    def __init__(self, name: str, work: Path, n_servers: int, mb: int, start_s: float):
        self.name, self.work = name, work
        self.servers = {f"fake{i}": [PY, str(HERE / "fake_server.py"), f"fake{i}", str(mb), str(start_s)]
                        for i in range(n_servers)}
        self.marker, self.env = "", {}
        if name.startswith("mcp-lazy"):
            home = work / f"home-{name.replace('/', '-')}"
            (home / "bin").mkdir(parents=True, exist_ok=True)
            shim = home / "bin/mcp-lazy-shim"
            subprocess.run(["cc", "-O2", "-o", str(shim), str(SHIM_SRC)], check=True)
            (home / "bin/mcp-lazyd").write_text(f'#!/bin/sh\nexec /usr/bin/python3 {LAZY_PY} "$@"\n')
            (home / "bin/mcp-lazyd").chmod(0o755)
            per = name.endswith("/ps")
            (home / "servers.json").write_text(json.dumps(
                {n: {"command": c[0], "args": c[1:], "idle": 600, **({"perSession": True} if per else {})}
                 for n, c in self.servers.items()}))
            self.home, self.marker, self.env = home, str(home), {"MCP_LAZY_HOME": str(home)}

    def cmd(self, server: str) -> list[str]:
        if self.name == "direct":
            return self.servers[server]
        if self.name == "per-session":
            return [PY, str(HERE / "ref_proxy.py"), str(self.work / f"cache-{server}.json"), "--"] + self.servers[server]
        return [str(self.home / "bin/mcp-lazy-shim"), server]

    def warm(self) -> None:
        """Fill the caches once, as a first-ever session would (not measured)."""
        if self.name == "direct":
            return
        cs = [self.open(s) for s in self.servers]
        for c in cs:
            c.close()
        if self.name.startswith("mcp-lazy"):
            self.stop_daemon()

    def open(self, server: str) -> Client:
        c = Client(self.cmd(server), env=self.env)
        c.call("initialize", INIT)
        c.notify("notifications/initialized")
        c.call("tools/list", {})
        return c

    def daemon_pid(self) -> int | None:
        if not self.env:
            return None
        r = subprocess.run(["/usr/bin/python3", "-c", f"import sys; sys.argv=['x']; exec(open({str(LAZY_PY)!r}).read().split('def main()')[0]); print(control('status')['daemon_pid'])"],
                           env={**os.environ, **self.env}, capture_output=True, text=True, timeout=30)
        try:
            return int(r.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return None

    def stop_daemon(self) -> None:
        subprocess.run(["/usr/bin/python3", str(LAZY_PY), "stop"], env={**os.environ, **self.env},
                       capture_output=True, timeout=30)
        time.sleep(1.5)


def text(r: dict) -> str:
    try:
        return r["result"]["content"][0]["text"]
    except (KeyError, IndexError, TypeError):
        return f"ERR {r.get('error')}"


def run_arm(arm: Arm, k: int) -> dict:
    arm.warm()
    t0 = time.perf_counter()
    sessions = []
    hs = []
    for _ in range(k):
        row = []
        for s in arm.servers:
            t = time.perf_counter()
            row.append(arm.open(s))
            hs.append(time.perf_counter() - t)
        sessions.append(row)
    open_s = time.perf_counter() - t0
    time.sleep(2)
    idle = measure([c for row in sessions for c in row], arm.daemon_pid())
    first, later = [], []
    for i, row in enumerate(sessions):
        for c in row:
            r, dt = c.call("tools/call", {"name": "echo", "arguments": {"text": "hi"}})
            assert text(r) == "hi", r
            (first if i == 0 else later).append(dt)
    time.sleep(2)
    awake = measure([c for row in sessions for c in row], arm.daemon_pid())
    shared = None
    if k > 1:
        a, b = sessions[0][0], sessions[1][0]
        base = int(text(a.call("tools/call", {"name": "bump", "arguments": {}})[0]))
        seen = int(text(b.call("tools/call", {"name": "bump", "arguments": {}})[0]))
        shared = seen == base + 1
    for row in sessions:
        for c in row:
            c.close()
    if arm.name.startswith("mcp-lazy"):
        arm.stop_daemon()
    ms = lambda xs: round(statistics.median(xs) * 1000, 1) if xs else None
    return {"arm": arm.name, "sessions": k, "servers": len(arm.servers), "idle": idle, "awake": awake,
            "handshake_ms_median": ms(hs), "handshake_ms_max": round(max(hs) * 1000, 1), "open_all_s": round(open_s, 2),
            "first_call_ms_session1": ms(first), "first_call_ms_other_sessions": ms(later),
            "sessions_share_state": shared}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions", default="1,2,4,8")
    ap.add_argument("--servers", type=int, default=4)
    ap.add_argument("--mb", type=int, default=80)
    ap.add_argument("--start-s", type=float, default=0.5)
    ap.add_argument("--arms", default="direct,per-session,mcp-lazy,mcp-lazy/ps")
    ap.add_argument("--json")
    a = ap.parse_args()
    work = Path(tempfile.mkdtemp(prefix="mcplz-h2h-"))
    rows = []
    try:
        for k in [int(x) for x in a.sessions.split(",")]:
            for name in a.arms.split(","):
                r = run_arm(Arm(name, work, a.servers, a.mb, a.start_s), k)
                rows.append(r)
                print(f"{name:12} K={k:<2} idle {r['idle']['total_mb']:7.1f} MB ({r['idle']['server_copies']} server copies)"
                      f"  awake {r['awake']['total_mb']:7.1f} MB ({r['awake']['server_copies']} copies)"
                      f"  handshake {r['handshake_ms_median']} ms  first call {r['first_call_ms_session1']} ms"
                      f" / others {r['first_call_ms_other_sessions']} ms  shared state {r['sessions_share_state']}",
                      flush=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if a.json:
        Path(a.json).write_text(json.dumps({"params": vars(a), "machine": os.uname().machine, "rows": rows}, indent=1))


if __name__ == "__main__":
    main()
