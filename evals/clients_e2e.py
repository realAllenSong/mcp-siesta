"""End to end with the real clients installed on this machine, in an isolated HOME (the user's own configs are never
read or written), with no model request:

  1. write each client's config with one stdio server (fake_server.py), as a user would have it
  2. `mcp-siesta import --all`, then run each real client against it:
       Claude Code    `claude mcp list`        (health check: starts the shim, initialize)
       Codex CLI      `codex app-server`       (initialize, thread/start, mcpServerStatus/list, mcpServer/tool/call)
       Gemini CLI     `gemini mcp list`        (connects: starts the shim, initialize, lists)
       Cursor         `cursor-agent mcp list-tools`   (starts the shim, lists the tools)
       Pi             `pi --mode rpc` + integrations/pi/mcp-siesta.ts  (/siesta lists and calls a tool)
       Claude Desktop config only (a GUI app): the entry it would run is run here and spoken to over MCP
  3. mixed clients: Codex and Pi sessions open at the same time share one server copy through one daemon
  4. `mcp-siesta restore`: every config file is byte-identical to step 1

    python3 clients_e2e.py [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
FAKE = HERE / "fake_server.py"
PI_EXT = REPO / "integrations" / "pi" / "mcp-siesta.ts"
PY = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "src"))
from mcpclient import MCP, INIT  # noqa: E402


def run(cmd, env, cwd, timeout=90):
    try:
        r = subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).strip()
    except FileNotFoundError:
        return None, "not installed"
    except subprocess.TimeoutExpired:
        return None, f"timed out after {timeout}s"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    a = ap.parse_args()
    home = tempfile.mkdtemp(prefix="mse", dir="/tmp")
    env = {k: v for k, v in os.environ.items() if not k.startswith("MCP_SIESTA") and k != "CODEX_HOME"}
    env.update({"HOME": home, "PYTHONPATH": str(REPO / "src")})
    entry = {"command": PY, "args": [str(FAKE), "fake", "5", "0.1"]}
    desktop = ("Library/Application Support/Claude/claude_desktop_config.json" if sys.platform == "darwin"
               else ".config/Claude/claude_desktop_config.json")
    files = {
        ".claude.json": json.dumps({"hasCompletedOnboarding": True,
                                    "mcpServers": {"fake": {"type": "stdio", **entry, "env": {}}}}, indent=2) + "\n",
        desktop: json.dumps({"mcpServers": {"fake": entry}}, indent=2) + "\n",
        ".codex/config.toml": f'model = "gpt-5"\n\n[mcp_servers.fake]\ncommand = {json.dumps(PY)}\n'
                              f'args = {json.dumps(entry["args"])}\n',
        ".cursor/mcp.json": json.dumps({"mcpServers": {"fake": entry}}, indent=2) + "\n",
        ".gemini/settings.json": json.dumps({"mcpServers": {"fake": entry}}, indent=2) + "\n",
    }
    for rel, text in files.items():
        p = Path(home, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    # what a user does once per client so it will run user-level servers in this folder (not mcp-siesta's doing)
    Path(home, ".gemini/trustedFolders.json").write_text(json.dumps({home: "TRUST_FOLDER",
                                                                      os.path.realpath(home): "TRUST_FOLDER"}))
    res = {"date": time.strftime("%Y-%m-%d"), "platform": sys.platform, "clients": {}}
    cli = [sys.executable, "-m", "mcp_siesta"]
    try:
        rc, out = run(cli + ["import", "--all"], env, home, 120)
        res["import"] = {"ok": rc == 0 and out.count("now go through") == 5, "output": out[-1500:]}
        print(out)
        imported = {rel: Path(home, rel).read_text() for rel in files}
        shim = os.path.join(home, ".mcp-siesta", "bin", "mcp-siesta-shim")

        def record(cid, level, ok, evidence):
            res["clients"][cid] = {"level": level, "ok": bool(ok), "evidence": evidence[-1200:]}
            print(f"{'PASS' if ok else 'FAIL'}  {cid:15} {level:10} {evidence.splitlines()[-1] if evidence else ''}")

        rc, out = run(["claude", "mcp", "list"], env, home)
        record("claude-code", "connect", rc == 0 and "fake: " + shim + " fake - ✔ Connected" in out, out)
        rc, out = run([sys.executable, str(HERE / "codex_appserver.py"), "fake", "echo", '{"text": "hi codex"}'], env, home, 150)
        try:
            d = json.loads(out.splitlines()[-1])
            ok = d["call"]["content"][0]["text"] == "hi codex" and "echo" in d["status"]["data"][0]["tools"]
            ev = f"tools listed: {sorted(d['status']['data'][0]['tools'])}; call echo -> {d['call']['content'][0]['text']!r}"
        except (ValueError, KeyError, IndexError, TypeError):
            ok, ev = False, out
        record("codex", "tool-call", ok, ev)
        rc, out = run(["gemini", "mcp", "list"], env, home)
        record("gemini", "connect", rc == 0 and "fake: " + shim in out and "Connected" in out, out)
        run(["cursor-agent", "mcp", "enable", "fake"], env, home)  # Cursor asks to approve each server once
        rc, out = run(["cursor-agent", "mcp", "list-tools", "fake"], env, home)
        record("cursor", "list-tools", rc == 0 and "Tools for fake (6)" in out and "echo (text)" in out, out)
        rc, out = run([sys.executable, str(HERE / "pi_rpc.py"), str(PI_EXT), "fake", "echo", '{"text": "hi pi"}'], env, home, 150)
        try:
            d = json.loads(out.splitlines()[0])
            ok, ev = d["call"] == ["hi pi"] and "fake: echo" in d["list"][0], json.dumps(d)
        except (ValueError, KeyError, IndexError, TypeError):
            ok, ev = False, out
        record("pi", "tool-call", ok, ev)
        cfg = json.loads(Path(home, desktop).read_text())["mcpServers"]["fake"]
        c = MCP([cfg["command"], *cfg["args"]], env=env, cwd=home)
        r, _ = c.call("initialize", INIT)
        txt = c.tool("echo", text="hi desktop")
        c.close()
        record("claude-desktop", "config", cfg["command"] == shim and r.get("result", {}).get("serverInfo", {}).get("name") == "fake"
               and txt == "hi desktop", f"entry {cfg}; initialize + echo through it -> {txt!r}")

        # mixed clients: a Codex session and a Pi session open at once, one shared server copy
        outs = {}

        def bg(name, cmd):
            outs[name] = run(cmd, env, home, 150)[1]
        t1 = threading.Thread(target=bg, args=("codex", [sys.executable, str(HERE / "codex_appserver.py"), "fake", "bump", "{}", "--hold", "12"]))
        t1.start()
        time.sleep(5)
        t2 = threading.Thread(target=bg, args=("pi", [sys.executable, str(HERE / "pi_rpc.py"), str(PI_EXT), "fake", "bump", "{}", "--hold", "6"]))
        t2.start()
        time.sleep(4)
        st = json.loads(run(cli + ["status", "--json"], env, home)[1])
        t1.join(), t2.join()
        try:
            codex_n = int(json.loads(outs["codex"].splitlines()[-1])["call"]["content"][0]["text"])
            pi_n = int(json.loads(outs["pi"].splitlines()[0])["call"][0])
        except (ValueError, KeyError, IndexError, TypeError):
            codex_n = pi_n = None
        running = [r for r in st.get("servers", []) if r["state"] == "running"]
        mixed = {"daemon_pid": st.get("daemon_pid"), "clients_connected": st.get("clients"),
                 "server_copies_running": len(running), "codex_bump": codex_n, "pi_bump": pi_n}
        mixed["ok"] = (len(running) == 1 and codex_n is not None and pi_n == codex_n + 1
                       and {"codex", "pi"} <= set(st.get("clients", {})))
        res["mixed_clients"] = mixed
        print(f"{'PASS' if mixed['ok'] else 'FAIL'}  mixed clients   {json.dumps(mixed)}")

        rewrote = {rel: Path(home, rel).read_text() != imported[rel] for rel in files}  # the client saved it itself
        rc, out = run(cli + ["restore"], env, home, 60)
        from mcp_siesta import clients as C
        by_file = {".claude.json": "claude-code", desktop: "claude-desktop", ".codex/config.toml": "codex",
                   ".cursor/mcp.json": "cursor", ".gemini/settings.json": "gemini"}
        same = {}
        for rel, text in files.items():
            now = Path(home, rel).read_text()
            cl = C.BY_ID[by_file[rel]]
            same[rel] = {"file_identical": now == text, "client_rewrote_file": rewrote[rel],
                         "entry_identical": cl.entries(now)["fake"].raw == cl.entries(text)["fake"].raw}
            same[rel]["ok"] = same[rel]["entry_identical"] and (same[rel]["file_identical"] or rewrote[rel])
        res["restore"] = same
        print(f"{'PASS' if all(v['ok'] for v in same.values()) else 'FAIL'}  restore         {json.dumps(same)}")
    finally:
        subprocess.run(cli + ["stop"], env=env, capture_output=True)
        time.sleep(0.5)
        subprocess.run(["pkill", "-f", home], capture_output=True)
        shutil.rmtree(home, ignore_errors=True)
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1))
    ok = res.get("import", {}).get("ok") and all(c["ok"] for c in res["clients"].values()) and \
        res.get("mixed_clients", {}).get("ok") and all(v["ok"] for v in res.get("restore", {}).values())
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
