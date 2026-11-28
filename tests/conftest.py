"""Shared helpers: an isolated HOME per test (so nothing touches the real ~/.claude.json, ~/.codex, ...), the CLI run
as a subprocess from this checkout, and a minimal MCP client speaking newline-delimited JSON-RPC over stdio."""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
FAKE = REPO / "evals" / "fake_server.py"
sys.path.insert(0, str(SRC))

from mcp_siesta import ENV_PREFIX, NAME, SHIM  # noqa: E402

PY = sys.executable
from mcpclient import INIT, MCP  # noqa: E402,F401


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
