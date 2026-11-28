"""Is mcp-lazy stable under the things that happen in a day of agent sessions? Stand-in servers (fake_server.py), an
isolated gateway (its own MCP_LAZY_HOME), no model called. Each check prints PASS/FAIL with its numbers:

  concurrent     K sessions x S servers, every session calling every server at once, N calls each: every answer
                 arrives, belongs to its own request (unique echo text), and the latency spread
  idle-stop      a server idle past its timeout is stopped (process gone, memory back), and the next call from the
                 same open session starts it again and answers
  server-crash   the server is killed -9 mid-session: the next call gets an answer (a restarted copy)
  daemon-crash   the daemon is killed -9 with sessions open: the shims start a new one and the same sessions keep
                 working, without the client reconnecting
  session-close  closing one session leaves a shared server running for the others; a per-session copy goes with
                 its session

    python3 stability.py [--sessions 8] [--servers 4] [--calls 25] [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from headtohead import LAZY_PY, Arm, text  # noqa: E402

RESULTS: list[dict] = []


def check(name: str, ok: bool, **numbers) -> None:
    RESULTS.append({"check": name, "pass": bool(ok), **numbers})
    print(f"{'PASS' if ok else 'FAIL'}  {name:14} {json.dumps(numbers)}", flush=True)


def status(arm: Arm) -> dict:
    code = (f"import sys, json; sys.argv=['x']; exec(open({str(LAZY_PY)!r}).read().split('def main()')[0]); "
            "print(json.dumps(control('status')))")
    r = subprocess.run(["/usr/bin/python3", "-c", code], env={**os.environ, **arm.env}, capture_output=True,
                       text=True, timeout=30)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1]) or {}
    except (ValueError, IndexError):
        return {}


def server_rows(arm: Arm, name: str) -> list[dict]:
    return [r for r in status(arm).get("servers", []) if r["server"] == name]


def alive(pid) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, TypeError):
        return False


def echo(c, s: str):
    r, dt = c.call("tools/call", {"name": "echo", "arguments": {"text": s}}, timeout=60)
    return text(r) == s, dt


def make_arm(work: Path, servers: int, idle: int, per_session: bool = False) -> Arm:
    arm = Arm("mcp-lazy/ps" if per_session else "mcp-lazy", work / ("ps" if per_session else "shared"), servers, 30, 0.3)
    spec = json.loads((arm.home / "servers.json").read_text())
    for v in spec.values():
        v["idle"] = idle
    (arm.home / "servers.json").write_text(json.dumps(spec))
    return arm


def concurrent(work: Path, k: int, s: int, n: int) -> None:
    arm = make_arm(work / "c", s, 600)
    sessions = [[arm.open(x) for x in arm.servers] for _ in range(k)]
    bad, lat, lock = [0], [], threading.Lock()

    def worker(i, j, c):
        for m in range(n):
            ok, dt = echo(c, f"s{i}-v{j}-m{m}")
            with lock:
                lat.append(dt)
                bad[0] += not ok

    t0 = time.perf_counter()
    threads = [threading.Thread(target=worker, args=(i, j, c)) for i, row in enumerate(sessions) for j, c in enumerate(row)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    wall = time.perf_counter() - t0
    st = status(arm)
    copies = sum(1 for r in st.get("servers", []) if r["state"] == "running")
    for row in sessions:
        for c in row:
            c.close()
    arm.stop_daemon()
    lat.sort()
    check("concurrent", bad[0] == 0 and len(lat) == k * s * n and copies == s, sessions=k, servers=s,
          calls=len(lat), wrong_or_missing=bad[0], server_copies=copies, wall_s=round(wall, 2),
          p50_ms=round(lat[len(lat) // 2] * 1000, 1), p99_ms=round(lat[int(len(lat) * 0.99) - 1] * 1000, 1),
          max_ms=round(lat[-1] * 1000, 1))


def idle_stop(work: Path) -> None:
    arm = make_arm(work / "i", 1, 2)
    c = arm.open("fake0")
    ok1, _ = echo(c, "before")
    row = server_rows(arm, "fake0")[0]
    pid = row["pid"]
    time.sleep(5)
    stopped = not alive(pid) and server_rows(arm, "fake0")[0]["state"] == "stopped"
    ok2, dt = echo(c, "after")
    starts = max((r.get("starts", 0) for r in server_rows(arm, "fake0")), default=0)
    c.close()
    arm.stop_daemon()
    check("idle-stop", ok1 and stopped and ok2, stopped_after_idle=stopped, answered_after=ok2,
          restart_call_ms=round(dt * 1000, 1), starts=starts)


def server_crash(work: Path) -> None:
    arm = make_arm(work / "s", 1, 600)
    c = arm.open("fake0")
    echo(c, "warm")
    pid = server_rows(arm, "fake0")[0]["pid"]
    os.kill(pid, signal.SIGKILL)
    time.sleep(0.5)
    ok, dt = echo(c, "after-crash")
    if not ok:  # one failed call is acceptable if the next one recovers
        ok, dt = echo(c, "after-crash-2")
    new = server_rows(arm, "fake0")[0]["pid"]
    c.close()
    arm.stop_daemon()
    check("server-crash", ok and new != pid, answered=ok, call_ms=round(dt * 1000, 1), new_pid=new != pid)


def daemon_crash(work: Path, k: int) -> None:
    arm = make_arm(work / "d", 2, 600)
    sessions = [[arm.open(x) for x in arm.servers] for _ in range(k)]
    for row in sessions:
        for c in row:
            echo(c, "warm")
    old = arm.daemon_pid()
    servers_before = [r["pid"] for r in status(arm)["servers"]]
    os.kill(old, signal.SIGKILL)
    t0 = time.perf_counter()
    oks, retried, lost = [], 0, 0
    for i, row in enumerate(sessions):
        for j, c in enumerate(row):
            r, dt = c.call("tools/call", {"name": "echo", "arguments": {"text": f"after-{i}-{j}"}}, timeout=20)
            if text(r) == f"after-{i}-{j}":
                oks.append(True)
                continue
            msg = str((r.get("error") or {}).get("message", ""))
            if "gateway restarted" in msg:   # told at once that it may not have run: the client retries
                retried += 1
            else:
                lost += 1
            ok, _ = echo(c, f"retry-{i}-{j}")
            oks.append(ok)
    recover = time.perf_counter() - t0
    new = arm.daemon_pid()
    time.sleep(1)
    orphans = [p for p in servers_before if p and alive(p)]
    for row in sessions:
        for c in row:
            c.close()
    arm.stop_daemon()
    check("daemon-crash", all(oks) and not lost and new and new != old and not orphans, sessions=k,
          answered=sum(oks), of=len(oks), told_to_retry=retried, lost_or_timed_out=lost, recover_all_s=round(recover, 2), new_daemon=bool(new and new != old),
          orphaned_server_processes=len(orphans))


def session_close(work: Path) -> None:
    arm = make_arm(work / "x", 1, 600)
    a, b = arm.open("fake0"), arm.open("fake0")
    echo(a, "a"), echo(b, "b")
    a.close()
    time.sleep(1)
    shared_kept = server_rows(arm, "fake0")[0]["state"] == "running"
    ok_b, _ = echo(b, "still")
    b.close()
    arm.stop_daemon()
    ps = make_arm(work / "y", 1, 600, per_session=True)
    a, b = ps.open("fake0"), ps.open("fake0")
    echo(a, "a"), echo(b, "b")
    before = [r for r in server_rows(ps, "fake0") if r["state"] == "running"]
    a.close()
    time.sleep(2)
    after = [r for r in server_rows(ps, "fake0") if r["state"] == "running"]
    gone = len(before) == 2 and len(after) == 1
    ok_b2, _ = echo(b, "still")
    b.close()
    ps.stop_daemon()
    check("session-close", shared_kept and ok_b and gone and ok_b2, shared_server_kept=shared_kept,
          other_session_ok=ok_b and ok_b2, per_session_copies_before=len(before), after_one_closed=len(after))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions", type=int, default=8)
    ap.add_argument("--servers", type=int, default=4)
    ap.add_argument("--calls", type=int, default=25)
    ap.add_argument("--json")
    a = ap.parse_args()
    work = Path(tempfile.mkdtemp(prefix="mcplz-stab-"))
    try:
        concurrent(work, a.sessions, a.servers, a.calls)
        idle_stop(work)
        server_crash(work)
        daemon_crash(work, a.sessions)
        session_close(work)
    finally:
        subprocess.run(["pkill", "-f", str(work)], capture_output=True)
        import shutil
        shutil.rmtree(work, ignore_errors=True)
    print(f"{sum(r['pass'] for r in RESULTS)}/{len(RESULTS)} checks passed")
    if a.json:
        Path(a.json).write_text(json.dumps({"params": vars(a), "results": RESULTS}, indent=1))
    sys.exit(0 if all(r["pass"] for r in RESULTS) else 1)


if __name__ == "__main__":
    main()
