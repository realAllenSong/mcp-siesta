"""A stand-in MCP server for the tests and evals: holds MB of memory (like a Node server's 80-250 MB), takes START_S
to come up (like npx), and has a stateful tool, so sharing one copy between sessions is visible.

    python3 fake_server.py NAME MB START_S

Tools: echo(text), bump() (a per-process counter), sleep(seconds), progress(steps) (sends notifications/progress
when the request carries a progressToken), whoami() (pid and working directory), getenv(name).
"""
import json
import os
import sys
import time

name, mb, start_s = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
time.sleep(start_s)
ballast = bytearray(mb * 2**20)
for i in range(0, len(ballast), 4096):
    ballast[i] = 1
count = 0
OBJ = {"type": "object", "properties": {}}
TOOLS = [{"name": "echo", "description": "Echo text back.",
          "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}},
         {"name": "bump", "description": "Add one to this server's counter and return it.", "inputSchema": OBJ},
         {"name": "sleep", "description": "Wait, then answer.",
          "inputSchema": {"type": "object", "properties": {"seconds": {"type": "number"}}}},
         {"name": "progress", "description": "Report progress, then answer.",
          "inputSchema": {"type": "object", "properties": {"steps": {"type": "integer"}}}},
         {"name": "whoami", "description": "This server's pid and working directory.", "inputSchema": OBJ},
         {"name": "getenv", "description": "One environment variable.",
          "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}}}}]
PROMPTS = [{"name": "hello", "description": "Say hello."}]


def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def reply(rid, result):
    send({"jsonrpc": "2.0", "id": rid, "result": result})


def text(rid, s):
    reply(rid, {"content": [{"type": "text", "text": str(s)}]})


for line in sys.stdin:
    try:
        m = json.loads(line)
    except ValueError:
        continue
    rid, method = m.get("id"), m.get("method")
    if rid is None:
        continue
    if method == "initialize":
        reply(rid, {"protocolVersion": m.get("params", {}).get("protocolVersion", "2025-06-18"),
                    "capabilities": {"tools": {}, "prompts": {}}, "serverInfo": {"name": name, "version": "1.0"},
                    "instructions": f"{name} is a test server."})
    elif method == "tools/list":
        reply(rid, {"tools": TOOLS})
    elif method == "prompts/list":
        reply(rid, {"prompts": PROMPTS})
    elif method == "resources/list":
        reply(rid, {"resources": []})
    elif method == "tools/call":
        p = m.get("params", {})
        a = p.get("arguments") or {}
        tool = p.get("name")
        if tool == "bump":
            count += 1
            text(rid, count)
        elif tool == "sleep":
            time.sleep(float(a.get("seconds", 1)))
            text(rid, "slept")
        elif tool == "progress":
            tok = (p.get("_meta") or {}).get("progressToken")
            n = int(a.get("steps", 3))
            for k in range(n):
                if tok is not None:
                    send({"jsonrpc": "2.0", "method": "notifications/progress",
                          "params": {"progressToken": tok, "progress": k + 1, "total": n}})
            text(rid, "done")
        elif tool == "whoami":
            text(rid, json.dumps({"pid": os.getpid(), "cwd": os.getcwd()}))
        elif tool == "getenv":
            text(rid, os.environ.get(a.get("name", ""), ""))
        elif tool == "echo":
            text(rid, a.get("text", ""))
        else:
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": f"unknown tool {tool}"}})
    elif method == "ping":
        reply(rid, {})
    else:
        send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": method}})
