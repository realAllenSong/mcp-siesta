"""Markdown tables from a head-to-head JSON, for the README.

    python3 tables.py results/h2h-realistic-....json [--sessions 1,8,32]
"""
from __future__ import annotations

import json
import sys

NAMES = {"mcp-siesta": "**mcp-siesta**", "ondemand-ref": "mcp-ondemand-style (ref.)",
         "per-session": "proxy per server per session (ref.)", "direct": "no gateway"}
ORDER = ["direct", "per-session", "ondemand-ref", "mcp-siesta"]


def mb(row, phase):
    if phase not in row:
        return "-"
    v = row[phase]["total_mb"]
    s = f"{v / 1024:.1f} GB" if v >= 1024 else f"{v:.0f} MB"
    return s + ("*" if phase in (row.get("extrapolated") or []) else "")


def main() -> None:
    data = json.load(open(sys.argv[1]))
    rows = data["rows"]
    ks = sorted({r["sessions"] for r in rows})
    if "--sessions" in sys.argv:
        want = {int(x) for x in sys.argv[sys.argv.index("--sessions") + 1].split(",")}
        ks = [k for k in ks if k in want]
    by = {(r["arm"], r["sessions"]): r for r in rows}
    arms = [a for a in ORDER if any(r["arm"] == a for r in rows)]
    for phase, title in (("idle", "idle, after the handshake"), ("awake", "every server called once per session")):
        print(f"\n| Memory, {title} | " + " | ".join(f"{k} session{'s' if k > 1 else ''}" for k in ks) + " |")
        print("| --- |" + " ---: |" * len(ks))
        for a in arms:
            print(f"| {NAMES[a]} | " + " | ".join(mb(by[(a, k)], phase) if (a, k) in by else "-" for k in ks) + " |")
    print("\n| Latency (median) | handshake, all sessions | handshake, sessions after the first | first call, cold server "
          "| first call, server another session started | sessions share server state |")
    print("| --- | ---: | ---: | ---: | ---: | :---: |")
    big = max(k for k in ks if all((a, k) in by and not by[(a, k)].get("extrapolated") for a in arms))
    for a in arms:
        r = by.get((a, big)) or {}
        f = lambda v: "-" if v is None else f"{v} ms"  # noqa: E731
        share = {True: "yes", False: "no", None: "-"}[r.get("sessions_share_state")]
        print(f"| {NAMES[a]} | {f(r.get('handshake_ms_median'))} | {f(r.get('handshake_ms_later_sessions_median'))} | "
              f"{f(r.get('first_call_ms_session1_median'))} | {f(r.get('first_call_ms_other_sessions_median'))} | {share} |")
    print(f"\n<sub>{data.get('machine')}, {data.get('metric')}, {data.get('date')}; K = {big} for latency. "
          "* extrapolated from the two largest measured K (memory is linear in K), not run.</sub>")


if __name__ == "__main__":
    main()
