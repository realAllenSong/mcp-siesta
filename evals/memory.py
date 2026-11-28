"""Memory of a process, measured the way the OS charges it, on macOS and Linux.

macOS: phys_footprint (what Activity Monitor shows and what macOS swaps and kills by; proc_pid_rusage).
Linux: Pss from /proc/PID/smaps_rollup (shared pages split between the processes sharing them), RSS if unreadable.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys

LINUX = sys.platform.startswith("linux")
METRIC = "Pss" if LINUX else "phys_footprint"


def footprint(pid: int) -> int:
    """Bytes, 0 if the process is gone or unreadable."""
    if sys.platform == "darwin":
        try:
            lib = ctypes.CDLL("/usr/lib/libproc.dylib")
            buf = (ctypes.c_uint64 * 40)()  # struct rusage_info_v4: 16-byte uuid, then uint64 fields
            if lib.proc_pid_rusage(ctypes.c_int(pid), ctypes.c_int(4), ctypes.byref(buf)) != 0:
                return 0
            return int(buf[9])  # ri_phys_footprint
        except Exception:  # noqa: BLE001
            return 0
    for path, key in ((f"/proc/{pid}/smaps_rollup", "Pss:"), (f"/proc/{pid}/status", "VmRSS:")):
        try:
            with open(path) as f:
                for line in f:
                    if line.startswith(key):
                        return int(line.split()[1]) * 1024
        except OSError:
            continue
    return 0


def ps_table() -> dict:
    """pid -> (ppid, command line)."""
    t = {}
    if LINUX:
        for p in os.listdir("/proc"):
            if not p.isdigit():
                continue
            try:
                with open(f"/proc/{p}/stat") as f:
                    raw = f.read()
                ppid = int(raw[raw.rindex(")") + 2:].split()[1])
                with open(f"/proc/{p}/cmdline", "rb") as f:
                    cmd = f.read().replace(b"\0", b" ").decode(errors="replace").strip()
                t[int(p)] = (ppid, cmd)
            except (OSError, ValueError, IndexError):
                pass
        return t
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True).stdout
    for ln in out.splitlines():
        parts = ln.split(None, 2)
        if len(parts) >= 2:
            t[int(parts[0])] = (int(parts[1]), parts[2] if len(parts) > 2 else "")
    return t


def tree(roots, t: dict) -> set:
    got, frontier = set(roots), set(roots)
    while frontier:
        frontier = {p for p, (pp, _) in t.items() if pp in frontier and p not in got}
        got |= frontier
    return {p for p in got if p in t}
