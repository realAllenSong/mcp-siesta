"""Drive a real Codex process (`codex app-server`, JSON-RPC over stdio) to list an MCP server's tools and call one,
with no model request: initialize, thread/start (ephemeral), mcpServerStatus/list, mcpServer/tool/call.

    HOME=... python3 codex_appserver.py SERVER TOOL '{"text": "hi"}' [--hold SECONDS]
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time


class AppServer:
    def __init__(self, cwd: str):
        self.p = subprocess.Popen(["codex", "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, cwd=cwd, text=True)
        self.q: queue.Queue = queue.Queue()
        self.n = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.p.stdout:
            try:
                self.q.put(json.loads(line))
            except ValueError:
                pass

    def call(self, method, params, timeout=60):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n")
        self.p.stdin.flush()
        end = time.time() + timeout
        while time.time() < end:
            try:
                m = self.q.get(timeout=max(0.05, end - time.time()))
            except queue.Empty:
                break
            if m.get("id") == self.n and "method" not in m:
                return m
        return {"error": f"no answer to {method} in {timeout}s"}

    def notify(self, method, params=None):
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, **({"params": params} if params else {})}) + "\n")
        self.p.stdin.flush()

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(10)
        except Exception:  # noqa: BLE001
            self.p.kill()


def main():
    server, tool, args = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
    hold = float(sys.argv[sys.argv.index("--hold") + 1]) if "--hold" in sys.argv else 0
    a = AppServer(os.getcwd())
    out = {"initialize": a.call("initialize", {"clientInfo": {"name": "mcp-siesta-e2e", "version": "1"}})}
    a.notify("initialized")
    t = a.call("thread/start", {"ephemeral": True, "cwd": os.getcwd()})
    out["thread_start_ok"] = "result" in t
    tid = ((t.get("result") or {}).get("thread") or {}).get("id")
    st = a.call("mcpServerStatus/list", {"threadId": tid, "serverName": server})
    out["status"] = st.get("result", st)
    c = a.call("mcpServer/tool/call", {"server": server, "threadId": tid, "tool": tool, "arguments": args})
    out["call"] = c.get("result", c)
    print(json.dumps(out)[:4000], flush=True)
    if hold:
        time.sleep(hold)
    a.close()


if __name__ == "__main__":
    main()
