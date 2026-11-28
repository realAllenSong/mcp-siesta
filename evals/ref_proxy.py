"""Reference "one proxy per session" lazy MCP wrapper: the design every open-source alternative we found uses
(WEBGRS/mcp-lazy, vzaliva/mcp-hotswap, askmegit/mcp-snooze, aspirin106/Lazy-Loader, kitepon/mcp-lazy,
sean9658/mcp-lazy, as of 2026-11-28): the client starts one wrapper per server per session; it answers the
handshake and lists from a cache file, starts its own copy of the server on the first other request, and forwards.
Python stdlib only, like WEBGRS and hotswap. Written for the head-to-head so their architecture can be measured
without running unreviewed third-party code here; it is deliberately minimal (no idle stop: not measured).

    python3 ref_proxy.py CACHE.json -- <server command...>
"""
import json
import os
import subprocess
import sys
import threading

cache_path = sys.argv[1]
cmd = sys.argv[sys.argv.index("--") + 1:]
cache = json.load(open(cache_path)) if os.path.exists(cache_path) else {}
proc = None
lock = threading.Lock()
out = sys.stdout


def send(obj):
    with lock:
        out.write(json.dumps(obj) + "\n")
        out.flush()


def pump(p):
    for line in p.stdout:
        try:
            m = json.loads(line)
        except ValueError:
            continue
        if m.get("id") == "__init__":
            continue
        send(m)


def ensure():
    global proc
    if proc is None:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": "__init__", "method": "initialize",
                                     "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                "clientInfo": {"name": "ref-proxy", "version": "1"}}}) + "\n")
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        proc.stdin.flush()
        threading.Thread(target=pump, args=(proc,), daemon=True).start()
    return proc


CACHED = ("initialize", "tools/list", "prompts/list", "resources/list")
for line in sys.stdin:
    try:
        m = json.loads(line)
    except ValueError:
        continue
    method, rid = m.get("method"), m.get("id")
    if rid is None and proc is None:
        continue  # notifications before the server exists
    if method in CACHED and method in cache:
        send({"jsonrpc": "2.0", "id": rid, "result": cache[method]})
        continue
    if method in CACHED:  # first run ever: ask the server once and remember
        p = subprocess.run(cmd, input="\n".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": x, "params": {}})
                                                for i, x in enumerate(CACHED)) + "\n",
                           capture_output=True, text=True, timeout=120)
        for ln in p.stdout.splitlines():
            r = json.loads(ln)
            if "result" in r:
                cache[CACHED[r["id"]]] = r["result"]
        json.dump(cache, open(cache_path, "w"))
        send({"jsonrpc": "2.0", "id": rid, "result": cache.get(method, {})})
        continue
    p = ensure()
    p.stdin.write(json.dumps(m) + "\n")
    p.stdin.flush()
