"""Shared helpers: an isolated HOME per test (so nothing touches the real ~/.claude.json, ~/.codex, ...), the CLI run
as a subprocess from this checkout, and a minimal MCP client speaking newline-delimited JSON-RPC over stdio."""
from __future__ import annotations

import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
FAKE = REPO / "evals" / "fake_server.py"
sys.path.insert(0, str(SRC))

from mcp_siesta import ENV_PREFIX, NAME, SHIM  # noqa: E402

PY = sys.executable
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


class Env:
    """An isolated HOME with mcp-siesta installed from this checkout."""

    def __init__(self, home: str):
        self.home = home
        self.rt = os.path.join(home, "." + NAME)
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(ENV_PREFIX) and k not in ("CODEX_HOME", "XDG_CONFIG_HOME")}
        self.env.update({"HOME": home, "PYTHONPATH": str(SRC), ENV_PREFIX + "_LINGER": "120"})
        self.clients: list = []

    @property
    def shim(self) -> str:
        return os.path.join(self.rt, "bin", SHIM)

    def cli(self, *args, check=True, timeout=120):
        r = subprocess.run([PY, "-m", "mcp_siesta", *args], env=self.env, capture_output=True, text=True,
                           timeout=timeout, cwd=self.home)
        if check and r.returncode:
            raise AssertionError(f"{NAME} {' '.join(args)} failed ({r.returncode}):\n{r.stdout}\n{r.stderr}")
        return r

    def servers(self, **specs):
        """Write servers.json: name -> dict(mb=, start=, **options) for fake servers."""
        os.makedirs(self.rt, exist_ok=True)
        data = {}
        for name, o in specs.items():
            o = dict(o)
            mb, start = o.pop("mb", 5), o.pop("start", 0.1)
            data[name] = {"command": PY, "args": [str(FAKE), name, str(mb), str(start)], **o}
        with open(os.path.join(self.rt, "servers.json"), "w") as f:
            json.dump(data, f)
        return data

    def session(self, key, cwd=None) -> MCP:
        c = MCP([self.shim, key], env=self.env, cwd=cwd or self.home)
        self.clients.append(c)
        return c

    def status(self) -> dict:
        r = self.cli("status", "--json", check=False)
        try:
            return json.loads(r.stdout)
        except ValueError:
            return {}

    def rows(self, server) -> list:
        return [r for r in self.status().get("servers", []) if r["server"] == server]

    def running(self, server) -> list:
        return [r for r in self.rows(server) if r["state"] == "running"]

    def daemon_pid(self):
        return self.status().get("daemon_pid")

    def stop(self):
        self.cli("stop", check=False)


def alive(pid) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (OSError, TypeError):
        return False


def until(pred, timeout=10.0, step=0.1):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v:
            return v
        time.sleep(step)
    return pred()


@pytest.fixture
def env():
    home = tempfile.mkdtemp(prefix="ms", dir="/tmp")
    e = Env(home)
    e.cli("install")
    try:
        yield e
    finally:
        for c in e.clients:
            c.close()
        e.stop()
        time.sleep(0.3)
        try:
            subprocess.run(["pkill", "-9", "-f", home], capture_output=True)
        except FileNotFoundError:  # slim Linux images have no procps
            pass
        shutil.rmtree(home, ignore_errors=True)
