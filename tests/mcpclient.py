"""A minimal MCP client: newline-delimited JSON-RPC over a child process's stdio (tests and evals)."""
from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import threading
import time

INIT = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "tests", "version": "1"}}


class MCP:
    """A client session: start a server command (here: the shim) and talk JSON-RPC to it."""

    def __init__(self, cmd, env=None, cwd=None):
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env=env, cwd=cwd, start_new_session=True)
        self.n = 0
        self.q: queue.Queue = queue.Queue()
        self.notes: list = []
        self.stderr = b""
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._err, daemon=True).start()

    def _read(self):
        for line in self.p.stdout:
            try:
                self.q.put(json.loads(line))
            except ValueError:
                pass
        self.q.put(None)

    def _err(self):
        self.stderr = self.p.stderr.read()

    def send(self, msg: dict):
        self.p.stdin.write((json.dumps(msg) + "\n").encode())
        self.p.stdin.flush()

    def request(self, method, params=None) -> int:
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, **({"params": params} if params is not None else {})})
        return self.n

    def wait(self, rid, timeout=30.0):
        end = time.time() + timeout
        while time.time() < end:
            try:
                m = self.q.get(timeout=max(0.01, end - time.time()))
            except queue.Empty:
                break
            if m is None:
                return {"error": {"message": "connection closed", "stderr": self.stderr.decode(errors="replace")}}
            if m.get("id") == rid and "method" not in m:
                return m
            self.notes.append(m)
        return {"error": {"message": f"no answer within {timeout}s"}}

    def call(self, method, params=None, timeout=30.0):
        t = time.perf_counter()
        r = self.wait(self.request(method, params), timeout)
        return r, time.perf_counter() - t

    def tool(self, name, timeout=30.0, **args):
        r, _ = self.call("tools/call", {"name": name, "arguments": args}, timeout)
        try:
            return r["result"]["content"][0]["text"]
        except (KeyError, IndexError, TypeError):
            return f"ERR {r.get('error')}"

    def handshake(self):
        r, _ = self.call("initialize", INIT)
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return r

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(5)
        except Exception:  # noqa: BLE001
            pass
        if self.p.poll() is None:
            try:
                os.killpg(self.p.pid, signal.SIGKILL)
            except OSError:
                pass
