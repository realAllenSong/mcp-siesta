"""Is an MCP server behind mcp-siesta the same as the server itself? For each server in ~/.mcp-siesta/servers.json:
start it directly (its original command) and through the gateway (the shim the session config now runs), and compare
  1. initialize: server name/version and capabilities
  2. tools/list, prompts/list, resources/list: names, descriptions and input schemas, exactly
  3. one read-only tool call with the same arguments: the result content
and measure the time to the first answer of each. No model is called.   python3 parity.py [--json out.json]
"""
from __future__ import annotations

import json
import os
import select
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
RT = os.environ.get("MCP_SIESTA_HOME") or f"{HOME}/.mcp-siesta"
SERVERS = json.load(open(f"{RT}/servers.json")) if os.path.exists(f"{RT}/servers.json") else {}
SHIM = f"{RT}/bin/mcp-siesta-shim"
# One read-only call per server (reads state, changes nothing, starts nothing heavy). None or missing = list-only.
# These are the author's servers; give your own with --probes '{"server": ["tool", {"arg": 1}]}'.
PROBES = {"asmo": ("day", {"day": "today"}), "thundertalk": ("local_status", {}),
          "rosetta-memory": ("list_projects", {}), "startup-os": ("status", {}),
          "MobileBuildMCP": ("session_show_defaults", {}), "chrome-devtools": None, "drawio": None, "pencil": None}
if "--probes" in sys.argv:
    PROBES = {k: tuple(v) if v else None for k, v in json.loads(sys.argv[sys.argv.index("--probes") + 1]).items()}
VOLATILE = ("timestamp", "generated", "uptime", "pid", "elapsed", "took", "duration")


class Client:
    def __init__(self, cmd: list[str], env: dict | None = None):
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  env={**os.environ, **(env or {})}, start_new_session=True, cwd=HOME)
        self.n, self.buf = 0, b""

    def call(self, method: str, params: dict | None = None, timeout: float = 90) -> tuple[dict, float]:
        self.n += 1
        msg = {"jsonrpc": "2.0", "id": self.n, "method": method, **({"params": params} if params is not None else {})}
        t = time.perf_counter()
        self.p.stdin.write((json.dumps(msg) + "\n").encode()); self.p.stdin.flush()
        end = time.time() + timeout
        while time.time() < end:
            while b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("id") == self.n:
                    return r, time.perf_counter() - t
            ready, _, _ = select.select([self.p.stdout], [], [], 0.5)
            if ready:
                chunk = os.read(self.p.stdout.fileno(), 1 << 20)
                if not chunk:
                    break
                self.buf += chunk
        return {"error": {"message": f"no answer to {method} within {timeout}s"}}, time.perf_counter() - t

    def notify(self, method: str):
        self.p.stdin.write((json.dumps({"jsonrpc": "2.0", "method": method}) + "\n").encode()); self.p.stdin.flush()

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(5)
        except Exception:
            pass
        if self.p.poll() is None:
            try:
                os.killpg(self.p.pid, 15)
            except (ProcessLookupError, PermissionError):
                pass


def session(cmd: list[str], probe, env=None) -> dict:
    c = Client(cmd, env)
    out = {}
    try:
        r, t = c.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "parity-eval", "version": "1"}})
        out["init"], out["init_s"] = r.get("result") or r, round(t, 3)
        c.notify("notifications/initialized")
        caps = (r.get("result") or {}).get("capabilities") or {}
        for kind in ("tools", "prompts", "resources"):
            if kind in caps:
                r, t = c.call(f"{kind}/list", {})
                out[kind] = (r.get("result") or {}).get(kind, r.get("error"))
                out[f"{kind}_s"] = round(t, 3)
        if probe:
            r, t = c.call("tools/call", {"name": probe[0], "arguments": probe[1]})
            out["call"], out["call_s"] = r.get("result") or r, round(t, 3)
            r, t = c.call("tools/call", {"name": probe[0], "arguments": probe[1]})
            out["call2_s"] = round(t, 3)
    finally:
        c.close()
    return out


def norm_text(result) -> str:
    """Result content as text with volatile numbers (times, pids) masked."""
    import re
    s = json.dumps(result, sort_keys=True, ensure_ascii=False)
    s = re.sub(r'"(%s)[^"]*":\s*[-\d.e]+' % "|".join(VOLATILE), r'"\1":0', s)
    return re.sub(r"\d{4}-\d\d-\d\dT[\d:.]+Z?", "T", s)


def compare(name: str, direct: dict, lazy: dict) -> dict:
    rep = {"server": name}
    di, li = direct.get("init", {}), lazy.get("init", {})
    rep["server_info_same"] = (di.get("serverInfo") or {}).get("name") == (li.get("serverInfo") or {}).get("name")
    rep["capabilities_same"] = sorted((di.get("capabilities") or {}).keys()) == sorted((li.get("capabilities") or {}).keys())
    for kind in ("tools", "prompts", "resources"):
        d, l = direct.get(kind) or [], lazy.get(kind) or []
        if not isinstance(d, list) or not isinstance(l, list):
            rep[f"{kind}_same"] = False
            continue
        key = lambda x: x.get("name") or x.get("uri") or ""
        dn, ln = {key(x): x for x in d}, {key(x): x for x in l}
        rep[f"{kind}_count"] = [len(dn), len(ln)]
        rep[f"{kind}_missing"] = sorted(set(dn) - set(ln))
        rep[f"{kind}_extra"] = sorted(set(ln) - set(dn))
        rep[f"{kind}_changed"] = sorted(k for k in set(dn) & set(ln)
                                        if json.dumps(dn[k], sort_keys=True) != json.dumps(ln[k], sort_keys=True))
        rep[f"{kind}_same"] = not (rep[f"{kind}_missing"] or rep[f"{kind}_extra"] or rep[f"{kind}_changed"])
    if "call" in direct or "call" in lazy:
        dc, lc = direct.get("call", {}), lazy.get("call", {})
        rep["call_ok"] = [not dc.get("isError") and "error" not in dc, not lc.get("isError") and "error" not in lc]
        rep["call_same"] = norm_text(dc.get("content")) == norm_text(lc.get("content"))
    rep["latency_s"] = {"direct": {k: direct.get(k) for k in ("init_s", "tools_s", "call_s", "call2_s")},
                        "lazy": {k: lazy.get(k) for k in ("init_s", "tools_s", "call_s", "call2_s")}}
    return rep


def main() -> int:
    out_json = sys.argv[sys.argv.index("--json") + 1] if "--json" in sys.argv else None
    skip = {out_json, sys.argv[sys.argv.index("--probes") + 1] if "--probes" in sys.argv else None}
    only = [a for a in sys.argv[1:] if not a.startswith("--") and a not in skip]
    reports = []
    for name, spec in SERVERS.items():
        if only and name not in only:
            continue
        if spec.get("disabled") or not (spec.get("orig") or spec).get("command"):
            continue
        orig = spec.get("orig") or spec  # mcp-siesta keeps the launch spec itself; legacy mcp-lazy under "orig"
        probe = PROBES.get(name)
        direct = session([orig["command"], *orig.get("args", [])], probe, orig.get("env"))
        lazy = session([SHIM, name], probe)
        rep = compare(name, direct, lazy)
        reports.append(rep)
        same = all(rep.get(f"{k}_same", True) for k in ("tools", "prompts", "resources")) and rep["server_info_same"]
        print(f"{name:16s} lists {'SAME' if same else 'DIFFERENT'}"
              f"  tools {rep.get('tools_count')}"
              + (f"  call {'SAME' if rep['call_same'] else 'DIFFERENT'} ok={rep['call_ok']}" if 'call_same' in rep else "  (list only)")
              + f"  first answer: direct init {direct.get('init_s')}s / lazy init {lazy.get('init_s')}s"
              + (f", first call direct {direct.get('call_s')}s / lazy {lazy.get('call_s')}s, again {lazy.get('call2_s')}s" if probe else ""),
              flush=True)
        for k in ("tools_missing", "tools_extra", "tools_changed"):
            if rep.get(k):
                print(f"    {k}: {rep[k]}")
    if out_json:
        json.dump(reports, open(out_json, "w"), indent=1, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
