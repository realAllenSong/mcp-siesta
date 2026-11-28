"""Head-to-head: what K agent sessions, each connected to the same S MCP servers, cost in memory and latency under

  direct        every session starts every server itself (what Claude Code, Codex, Cursor... do without a gateway)
  per-session   one lazy proxy per server per session, each starting its own copy of the server on first use: the
                design of WEBGRS/mcp-lazy, vzaliva/mcp-hotswap, askmegit/mcp-snooze, aspirin106/Lazy-Loader,
                kitepon/mcp-lazy, sean9658/mcp-lazy (see ref_proxy.py; a reference implementation, not their code)
  ondemand-ref  one ~49 MB proxy per session in front of one ~66 MB shared daemon: the memory model of
                elis132/mcp-ondemand from its README (see ondemand_ref.py; a reference emulation, not its code)
  mcp-siesta    a ~1 MB C shim per server per session, one daemon, one copy of each server shared by all sessions
                (servers marked perSession get one copy per session that uses them)

Server profiles (fake_server.py stand-ins, so runs are reproducible and need no real servers):
  synthetic     S servers of MB each, START_S to come up
  realistic     the 8 servers measured on the author's Mac (real_footprint.py, 2026-11-28): chrome-devtools 207 MB
                and MobileBuildMCP 244 MB (both perSession: they keep a browser / build state), drawio 142,
                thundertalk 85, rosetta-memory 60, startup-os 12, pencil 6, asmo 2 MB, with their start times

Measured (memory.py: phys_footprint on macOS, Pss on Linux) for every process the sessions cause (servers, proxies,
shims, daemons; not the client itself): idle (after initialize + tools/list) and awake (after one tool call per server
per session); handshake and first-call latency; whether sessions share server state. Memory grows linearly with K
in every arm, so a combination predicted above --budget-gb is not run: it is extrapolated from the two largest
measured K of the same arm and marked "extrapolated". No model is called.

    python3 headtohead.py [--profile realistic] [--sessions 1,2,4,8,16,32] [--budget-gb 6] [--json out.json]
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
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(HERE))
from mcpclient import MCP  # noqa: E402
from memory import METRIC, footprint, ps_table, tree  # noqa: E402

SRC = REPO / "src"
PY = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable
INIT = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "h2h", "version": "1"}}
REALISTIC = [  # name, MB, start s, perSession  (real_footprint.py on an M3 Max, 2026-11-28)
    ("chrome-devtools", 207, 4.0, True), ("MobileBuildMCP", 244, 1.55, True), ("drawio", 142, 1.47, False),
    ("thundertalk", 85, 0.86, False), ("rosetta-memory", 60, 0.48, False), ("startup-os", 12, 0.07, False),
    ("pencil", 6, 0.02, False), ("asmo", 2, 0.01, False)]
ONDEMAND_PROXY_MB, ONDEMAND_DAEMON_MB = 49, 66


def python_base_mb() -> float:
    """What an idle fake_server.py weighs with no ballast, so a server of N MB gets N minus this as ballast."""
    c = MCP([PY, str(HERE / "fake_server.py"), "base", "0", "0"])
    c.call("initialize", INIT)
    time.sleep(0.5)
    mb = footprint(c.p.pid) / 2**20
    c.close()
    return mb


def is_server(cmd: str) -> bool:
    parts = cmd.split()
    return len(parts) > 1 and parts[1].endswith("fake_server.py")


def measure(clients, daemon) -> dict:
    t = ps_table()
    roots = {c.p.pid for c in clients} | ({daemon} if daemon else set())
    pids = tree(roots, t)
    fp = {p: footprint(p) for p in pids}
    servers = [p for p in pids if is_server(t[p][1])]
    rest = [p for p in pids if p not in servers]
    return {"total_mb": round(sum(fp.values()) / 2**20, 1), "processes": len(pids), "server_copies": len(servers),
            "servers_mb": round(sum(fp[p] for p in servers) / 2**20, 1),
            "gateway_mb": round(sum(fp[p] for p in rest) / 2**20, 1)}


class Arm:
    def __init__(self, name, work: Path, servers: dict, base_mb: float):
        """servers: name -> (MB, start s, perSession)."""
        self.name, self.work, self.servers = name, work, servers
        work.mkdir(parents=True, exist_ok=True)
        self.cmds = {n: [PY, str(HERE / "fake_server.py"), n, str(max(0, round(mb - base_mb))), str(st)]
                     for n, (mb, st, _ps) in servers.items()}
        self.env = {}
        self.home = None
        if name in ("mcp-siesta", "ondemand-ref"):
            home = work / f"home-{name}"
            (home / "bin").mkdir(parents=True, exist_ok=True)
            self.home = home
            self.env = {"MCP_SIESTA_HOME": str(home), "PYTHONPATH": str(SRC)}
            run_cli(self.env, "install")
            if name == "ondemand-ref":  # a daemon weighing what mcp-ondemand's does
                (home / "bin/od_daemon.py").write_text(
                    "import os, sys\n"
                    f"sys.path[:0] = [{str(HERE)!r}, {str(SRC)!r}]\n"
                    "from memory import footprint\n"
                    "from mcp_siesta.cli import main\n"
                    f"target = {ONDEMAND_DAEMON_MB} - 10  # the daemon itself adds ~10 MB once serving\n"
                    "b = bytearray(max(0, int((target - footprint(os.getpid()) / 2**20) * 2**20)))\n"
                    "for i in range(0, len(b), 4096):\n    b[i] = 1\n"
                    "main()\n")
                (home / "bin/mcp-siestad").write_text(f'#!/bin/sh\nexec {PY} {home / "bin/od_daemon.py"} "$@"\n')
            (home / "servers.json").write_text(json.dumps(
                {n: {"command": c[0], "args": c[1:], "idle": 600, **({"perSession": True} if servers[n][2] else {})}
                 for n, c in self.cmds.items()}))

    def session_cmds(self) -> list:
        """The processes a client starts for one session."""
        if self.name == "direct":
            return [(n, c) for n, c in self.cmds.items()]
        if self.name == "per-session":
            return [(n, [PY, str(HERE / "ref_proxy.py"), str(self.work / f"cache-{n}.json"), "--"] + c)
                    for n, c in self.cmds.items()]
        if self.name == "ondemand-ref":
            return [("*", [PY, str(HERE / "ondemand_ref.py"), str(ONDEMAND_PROXY_MB), *self.cmds])]
        return [(n, [str(self.home / "bin/mcp-siesta-shim"), n]) for n in self.cmds]

    def open_session(self):
        """Start one session's servers in parallel, as a client does; returns [(name, MCP, handshake s)]."""
        out, lock = [], threading.Lock()

        def one(n, cmd):
            t = time.perf_counter()
            c = MCP(cmd, env={**os.environ, **self.env}, cwd=str(self.work))
            c.call("initialize", INIT, timeout=120)
            c.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            c.call("tools/list", {}, timeout=120)
            with lock:
                out.append((n, c, time.perf_counter() - t))
        ts = [threading.Thread(target=one, args=nc) for nc in self.session_cmds()]
        [t.start() for t in ts]
        [t.join() for t in ts]
        return out

    def warm(self) -> None:
        """Fill the caches once, as a first-ever session would (not measured)."""
        if self.name == "direct":
            return
        for _n, c, _t in self.open_session():
            c.close()
        self.stop_daemon()

    def daemon_pid(self):
        if not self.home:
            return None
        r = run_cli(self.env, "status", "--json")
        try:
            return json.loads(r.stdout).get("daemon_pid")
        except ValueError:
            return None

    def stop_daemon(self) -> None:
        if self.home:
            run_cli(self.env, "stop")
            time.sleep(1.5)


def run_cli(env, *args):
    return subprocess.run([PY, "-m", "mcp_siesta", *args], env={**os.environ, **env}, capture_output=True, text=True,
                          timeout=120)


def text(r: dict) -> str:
    try:
        return r["result"]["content"][0]["text"]
    except (KeyError, IndexError, TypeError):
        return f"ERR {r.get('error')}"


def call_all(sessions, tool, args) -> list:
    """One call per server per session, all sessions at once; returns [(session index, latency s, answer)]."""
    out, lock = [], threading.Lock()

    def one(i, n, c):
        name = f"{n}__{tool}" if n == "*" else tool
        if n == "*":  # the ondemand-ref proxy: one call per server through its single entry
            for srv in c_servers[0]:
                r, dt = c.call("tools/call", {"name": f"{srv}__{tool}", "arguments": args}, timeout=180)
                with lock:
                    out.append((i, dt, text(r)))
            return
        r, dt = c.call("tools/call", {"name": name, "arguments": args}, timeout=180)
        with lock:
            out.append((i, dt, text(r)))
    ts = [threading.Thread(target=one, args=(i, n, c)) for i, row in enumerate(sessions) for n, c, _t in row]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return out


c_servers = [[]]


def run_arm(arm: Arm, k: int, awake: bool) -> dict:
    c_servers[0] = list(arm.cmds)
    arm.warm()
    sessions, hs, warm = [], [], []
    for i in range(k):
        row = arm.open_session()
        sessions.append(row)
        hs += [t for _n, _c, t in row]
        if i:
            warm += [t for _n, _c, t in row]
    time.sleep(2)
    clients = [c for row in sessions for _n, c, _t in row]
    idle = measure(clients, arm.daemon_pid())
    res = {"arm": arm.name, "sessions": k, "servers": len(arm.cmds), "idle": idle,
           "handshake_ms_median": round(statistics.median(hs) * 1000, 1), "handshake_ms_max": round(max(hs) * 1000, 1),
           # sessions after the first: for the gateways the daemon is already up (the first session starts it)
           "handshake_ms_later_sessions_median": round(statistics.median(warm) * 1000, 1) if warm else None}
    if awake:
        first = call_all(sessions[:1], "echo", {"text": "hi"})          # session 1: cold servers
        later = call_all(sessions[1:], "echo", {"text": "hi"}) if k > 1 else []
        assert all(a == "hi" for _i, _d, a in first + later), [a for _i, _d, a in first + later if a != "hi"][:3]
        time.sleep(2)
        res["awake"] = measure(clients, arm.daemon_pid())
        ms = lambda xs: round(statistics.median(xs) * 1000, 1) if xs else None  # noqa: E731
        res["first_call_ms_session1_median"] = ms([d for _i, d, _a in first])
        res["first_call_ms_session1_max"] = round(max(d for _i, d, _a in first) * 1000, 1)
        res["first_call_ms_other_sessions_median"] = ms([d for _i, d, _a in later])
        if k > 1:
            shared = next(n for n, v in arm.servers.items() if not v[2])  # a server meant to be shared
            pick = "*" if arm.name == "ondemand-ref" else shared
            _n0, c0, _ = next(x for x in sessions[0] if x[0] == pick)
            _n1, c1, _ = next(x for x in sessions[1] if x[0] == pick)
            tool = f"{shared}__bump" if pick == "*" else "bump"
            base = int(text(c0.call("tools/call", {"name": tool, "arguments": {}})[0]))
            seen = int(text(c1.call("tools/call", {"name": tool, "arguments": {}})[0]))
            res["sessions_share_state"] = seen == base + 1
    for c in clients:
        c.close()
    arm.stop_daemon()
    return res


def predict(rows, arm, k, phase):
    """Linear fit through the two largest measured K of this arm (memory is a + b*K in every design here)."""
    pts = sorted((r["sessions"], r[phase]["total_mb"]) for r in rows
                 if r["arm"] == arm and phase in r and not r.get("extrapolated"))
    if len(pts) < 2:
        return None
    (k1, m1), (k2, m2) = pts[-2], pts[-1]
    b = (m2 - m1) / (k2 - k1)
    return m2 + b * (k - k2)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", choices=["synthetic", "realistic"], default="realistic")
    ap.add_argument("--sessions", default="1,2,4,8,16,32")
    ap.add_argument("--servers", type=int, default=8, help="synthetic profile")
    ap.add_argument("--mb", type=int, default=30, help="synthetic profile")
    ap.add_argument("--start-s", type=float, default=0.5, help="synthetic profile")
    ap.add_argument("--arms", default="direct,per-session,ondemand-ref,mcp-siesta")
    ap.add_argument("--budget-gb", type=float, default=6.0, help="largest predicted footprint actually run")
    ap.add_argument("--json")
    a = ap.parse_args()
    if a.profile == "realistic":
        servers = {n: (mb, st, ps) for n, mb, st, ps in REALISTIC}
    else:
        servers = {f"fake{i}": (a.mb, a.start_s, False) for i in range(a.servers)}
    base = python_base_mb()
    print(f"profile {a.profile}: {len(servers)} servers, {sum(v[0] for v in servers.values())} MB per full set; "
          f"python base {base:.1f} MB; metric {METRIC}", flush=True)
    work = Path(tempfile.mkdtemp(prefix="msh2h", dir="/tmp"))
    rows = []
    try:
        for k in [int(x) for x in a.sessions.split(",")]:
            for name in a.arms.split(","):
                row = {"arm": name, "sessions": k}
                skip = []
                for phase in ("idle", "awake"):
                    p = predict(rows, name, k, phase)
                    if p is not None and p > a.budget_gb * 1024:
                        row[phase] = {"total_mb": round(p, 1)}
                        skip.append(phase)
                if "idle" in skip:
                    row["extrapolated"] = ["idle", "awake"] if "awake" in skip else ["idle"]
                    if "awake" not in skip:
                        row.pop("awake", None)
                    rows.append(row)
                    print(f"{name:12} K={k:<2} extrapolated (over {a.budget_gb} GB): "
                          f"idle {row['idle']['total_mb']} MB  awake {row.get('awake', {}).get('total_mb')} MB", flush=True)
                    continue
                r = run_arm(Arm(name, work / f"{name}-{k}", servers, base), k, awake="awake" not in skip)
                if "awake" in skip:
                    r["awake"] = row["awake"]
                    r["extrapolated"] = ["awake"]
                rows.append(r)
                aw = r.get("awake", {})
                print(f"{name:12} K={k:<2} idle {r['idle']['total_mb']:8.1f} MB ({r['idle']['server_copies']} copies)"
                      f"  awake {aw.get('total_mb', 0):8.1f} MB ({aw.get('server_copies', '-')} copies)"
                      f"{' [extrapolated]' if r.get('extrapolated') else ''}"
                      f"  handshake {r['handshake_ms_median']} ms  first call {r.get('first_call_ms_session1_median')} ms"
                      f" / others {r.get('first_call_ms_other_sessions_median')} ms  shared {r.get('sessions_share_state')}",
                      flush=True)
    finally:
        for pat in (str(work), "fake_server.py"):
            try:
                subprocess.run(["pkill", "-f", pat], capture_output=True)
            except FileNotFoundError:  # slim Linux images have no procps
                pass
        shutil.rmtree(work, ignore_errors=True)
    if a.json:
        Path(a.json).write_text(json.dumps({"params": vars(a), "machine": f"{sys.platform} {os.uname().machine}",
                                            "metric": METRIC, "python_base_mb": round(base, 1),
                                            "servers": {n: {"mb": v[0], "start_s": v[1], "perSession": v[2]}
                                                        for n, v in servers.items()},
                                            "date": time.strftime("%Y-%m-%d"), "rows": rows}, indent=1))


if __name__ == "__main__":
    main()
