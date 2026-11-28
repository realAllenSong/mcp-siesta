"""Drive a real Pi process (`pi --mode rpc`) with the mcp-siesta extension, with no model request: the extension's
/siesta command lists the tools it registered and calls one through the shim (extension commands run locally).

    HOME=... python3 pi_rpc.py EXTENSION.ts SERVER TOOL '{"text": "hi"}' [--hold SECONDS]
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time


def main():
    ext, server, tool, args = sys.argv[1:5]
    hold = float(sys.argv[sys.argv.index("--hold") + 1]) if "--hold" in sys.argv else 0
    p = subprocess.Popen(["pi", "--mode", "rpc", "--no-session", "-e", ext], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=os.getcwd())
    q: queue.Queue = queue.Queue()

    def read():
        buf = b""
        while True:
            chunk = p.stdout.read1(65536) if hasattr(p.stdout, "read1") else p.stdout.read(1)
            if not chunk:
                q.put(None)
                return
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                try:
                    q.put(json.loads(line.decode().rstrip("\r")))
                except ValueError:
                    pass
    threading.Thread(target=read, daemon=True).start()

    def send(msg):
        p.stdin.write((json.dumps(msg) + "\n").encode())
        p.stdin.flush()

    def notes(timeout=60, want=1):
        got, end = [], time.time() + timeout
        while time.time() < end and len(got) < want:
            try:
                m = q.get(timeout=0.2)
            except queue.Empty:
                continue
            if m is None:
                break
            if m.get("type") == "extension_ui_request" and m.get("method") == "notify":
                got.append(m.get("message"))
        return got

    out = {}
    send({"id": "1", "type": "prompt", "message": "/siesta"})
    out["list"] = notes()
    send({"id": "2", "type": "prompt", "message": f"/siesta call {server} {tool} {args}"})
    out["call"] = notes()
    print(json.dumps(out), flush=True)
    if hold:
        time.sleep(hold)
    p.stdin.close()
    try:
        p.wait(10)
    except subprocess.TimeoutExpired:
        p.kill()
    if not out["list"]:
        print(p.stderr.read().decode(errors="replace")[-2000:], file=sys.stderr)


if __name__ == "__main__":
    main()
